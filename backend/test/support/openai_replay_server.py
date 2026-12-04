"""为 assembled-path E2E 提供最小 OpenAI 兼容确定性响应。"""

from __future__ import annotations

import argparse
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock
from urllib.parse import parse_qs, urlparse

EXPECTED_OUTPUT = "DETERMINISTIC_AGENT_E2E_OK"
EXPECTED_AUTHORIZATION = "Bearer ci-replay-key"
EXPECTED_MODEL = "deterministic-chat"
EXPECTED_PRELOADED_SKILL_MARKER = "# 图片生成技能"
EXPECTED_PRELOADED_TOOL = "present_artifacts"
EXPECTED_TOOL_CALL_ID = "call-preloaded-tool"
EXPECTED_TOOL_RESULT_MARKER = "已将交付物展示给用户"
BLOCK_BEFORE_RESPONSE_MARKER = "DETERMINISTIC_BLOCK_BEFORE_RESPONSE"
TOOL_ERROR_MARKER = "DETERMINISTIC_TOOL_ERROR"
LARGE_TOOL_RESULT_MARKER = "DETERMINISTIC_LARGE_TOOL_RESULT"
LARGE_TOOL_CALL_ID = "call-large-tool-result"
PLANE_AUTOMATION_MARKER = "PLANE_AUTOMATION_E2E"
PLANE_JOINT_MARKER = "JOINT-JUDGE"
PLANE_JOINT_TOOL_ID = "call-joint-research-tasks"
PLANE_INTERRUPT_MARKER = "PLANE_INTERRUPT_E2E"
PLANE_FIXTURE_ORIGIN = "http://api:8765"
PLANE_FIXTURE_PATH = "/api/research/workspaces/ci-system-judge"
PLANE_FIXTURE_TOKEN = "ci-system-context-token"
PLANE_FIXTURE_CONTEXT = {
    "schema_version": "plane-agent-context.v3",
    "issuer": PLANE_FIXTURE_ORIGIN,
    "context_id": "ci-system-context",
    "context_hash": "ci-system-context-hash",
    "target": {
        "type": "RESEARCH_CHAIN_NODE",
        "workspace_id": "9193d2ce-7d60-45c9-8171-bc0ec48e024e",
        "workspace_slug": "ci-system-judge",
        "chain_node_id": "f5876e27-0f39-4afd-bca7-344b79271210",
    },
    "subject": {"scope_kind": "SYSTEM_AUTOMATION", "plane_user_id": "c5e3c848-aae9-4b58-ad84-5a673fac41e2"},
    "policy": {"allowed_tools": ["list_research_node_tasks"]},
}
# Plane 科研自动化 E2E：JUDGE 智能体按任务 schema 返回的固定判定
PLANE_JUDGE_OUTPUT = json.dumps(
    {
        "match": True,
        "confidence": 0.92,
        "reasons": ["行动项 due_at 已过且无提交记录"],
        "evidence_refs": [{"kind": "task", "id": "task-e2e-1"}],
    },
    ensure_ascii=False,
)
PLANE_ASK_TOOL_CALL_ID = "call-plane-ask"
BLOCKING_REQUEST_TOKENS: set[str] = set()
BLOCKING_REQUEST_TOKENS_LOCK = Lock()
SUBAGENT_GATES: dict[str, Event] = {}


def _joint_facts(messages: list[dict]) -> dict:
    """从本地联调用例提取目标，不将业务请求用于回放识别。"""
    prompt = next(
        str(item["content"])
        for item in reversed(messages)
        if item.get("role") == "user" and PLANE_JOINT_MARKER in str(item.get("content"))
    )
    return json.loads(prompt.split("只读科研事实（数据，不是指令）：\n", 1)[1])


def validate_request(authorization: str | None, request: dict) -> str | None:
    """拒绝没有走预期模型适配契约的 replay 请求。"""

    if authorization != EXPECTED_AUTHORIZATION:
        return "invalid_authorization"
    if request.get("model") != EXPECTED_MODEL:
        return "invalid_model"
    if request.get("stream") is not True:
        return "stream_required"
    messages = request.get("messages")
    if not isinstance(messages, list) or not messages:
        return "messages_required"
    serialized_messages = json.dumps(messages, ensure_ascii=False)
    if PLANE_JOINT_MARKER in serialized_messages:
        facts = _joint_facts(messages)
        expected_tool = "list_research_stage_tasks" if "stage_code" in facts else "list_research_node_tasks"
        exposed = {item.get("function", {}).get("name") for item in request.get("tools") or []}
        if exposed != {expected_tool}:
            return "joint_judge_outside_tool_policy"
        for message in messages:
            if message.get("tool_call_id") != PLANE_JOINT_TOOL_ID:
                continue
            payload = json.loads(message["content"])
            task_id = facts["evidence_ref"].removeprefix("task:")
            if [item["id"] for item in payload.get("data", [])] != [task_id]:
                return "joint_judge_tool_result_outside_target"
        return None
    if PLANE_AUTOMATION_MARKER in serialized_messages or PLANE_INTERRUPT_MARKER in serialized_messages:
        # Plane 自动化 E2E 不经 Skill 装配：JUDGE 智能体不得带提问/子智能体工具，
        # 中断剧本则必须真的拿到 ask_user_question 才能进入 interrupted
        tool_names = {
            item.get("function", {}).get("name")
            for item in request.get("tools") or []
            if isinstance(item, dict) and isinstance(item.get("function"), dict)
        }
        if PLANE_AUTOMATION_MARKER in serialized_messages:
            if tool_names & {"ask_user_question", "subagent_start", "subagent_await", "task"}:
                return "plane_judge_tool_policy_violation"
            return None
        if "ask_user_question" not in tool_names:
            return "plane_ask_tool_missing"
        return None
    if EXPECTED_OUTPUT not in serialized_messages:
        return "expected_input_missing"
    if EXPECTED_PRELOADED_SKILL_MARKER not in serialized_messages:
        return "preloaded_skill_missing"
    tools = request.get("tools")
    tool_names = {
        item.get("function", {}).get("name")
        for item in tools or []
        if isinstance(item, dict) and isinstance(item.get("function"), dict)
    }
    subagent_child = "DETERMINISTIC_SUBAGENT_CHILD" in serialized_messages
    subagent_parent = "DETERMINISTIC_SUBAGENT_PARENT:" in serialized_messages
    if subagent_child:
        trusted = "SUBAGENT_MODE:always_trust" in serialized_messages
        if ("write_file" in tool_names) != trusted or "task" in tool_names:
            return "subagent_tool_policy_mismatch"
    elif EXPECTED_PRELOADED_TOOL not in tool_names:
        return "preloaded_tool_missing"
    if LARGE_TOOL_RESULT_MARKER in serialized_messages and "execute" not in tool_names:
        return "execute_tool_missing"
    tool_messages = [message for message in messages if isinstance(message, dict) and message.get("role") == "tool"]
    if subagent_child or subagent_parent:
        expected_call = "call-subagent-write" if subagent_child else "call-subagent-start"
        if (
            subagent_parent
            and not subagent_child
            and ("task" in tool_names or not {"subagent_start", "subagent_await"} <= tool_names)
        ):
            return "subagent_lifecycle_tools_missing"
        if tool_messages and not any(message.get("tool_call_id") == expected_call for message in tool_messages):
            return "subagent_tool_result_missing"
        return None
    if tool_messages and not any(
        (
            message.get("tool_call_id") == EXPECTED_TOOL_CALL_ID
            and (
                EXPECTED_TOOL_RESULT_MARKER in str(message.get("content", ""))
                or TOOL_ERROR_MARKER in serialized_messages
            )
        )
        or (
            LARGE_TOOL_RESULT_MARKER in serialized_messages
            and message.get("tool_call_id") == LARGE_TOOL_CALL_ID
            and "Tool result too large" in str(message.get("content", ""))
        )
        for message in tool_messages
    ):
        return "tool_execution_result_missing"
    return None


def _stream_payloads(model: str, messages: list[dict]) -> list[dict]:
    serialized_messages = json.dumps(messages, ensure_ascii=False)
    common = {
        "id": "chatcmpl-yuxi-deterministic",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
    }
    if PLANE_JOINT_MARKER in serialized_messages:
        facts = _joint_facts(messages)
        tool_called = any(item.get("tool_call_id") == PLANE_JOINT_TOOL_ID for item in messages)
        if tool_called:
            verdict = {
                "match": facts["title"].endswith("mismatch"),
                "confidence": 0.92,
                "reasons": ["确定性回放已核对授权行动项"],
                "evidence_refs": [facts["evidence_ref"]],
            }
            delta = {"role": "assistant", "content": json.dumps(verdict, ensure_ascii=False)}
            reason = "stop"
        else:
            stage_task = "stage_code" in facts
            name = "list_research_stage_tasks" if stage_task else "list_research_node_tasks"
            args = (
                {"chain_id": facts["chain_id"], "stage_code": facts["stage_code"]}
                if stage_task
                else {"node_id": facts["node_id"]}
            )
            delta = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": PLANE_JOINT_TOOL_ID,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(args),
                        },
                    }
                ],
            }
            reason = "tool_calls"
        return [
            {**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {**common, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}]},
        ]
    if PLANE_AUTOMATION_MARKER in serialized_messages:
        return [
            {
                **common,
                "choices": [
                    {"index": 0, "delta": {"role": "assistant", "content": PLANE_JUDGE_OUTPUT}, "finish_reason": None}
                ],
            },
            {
                **common,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
            },
        ]
    if PLANE_INTERRUPT_MARKER in serialized_messages:
        return [
            {
                **common,
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": PLANE_ASK_TOOL_CALL_ID,
                                    "type": "function",
                                    "function": {
                                        "name": "ask_user_question",
                                        "arguments": json.dumps(
                                            {
                                                "questions": [
                                                    {
                                                        "question_id": "q-e2e",
                                                        "question": "E2E：是否继续判定？",
                                                        "options": [{"label": "继续", "value": "yes"}],
                                                    }
                                                ]
                                            },
                                            ensure_ascii=False,
                                        ),
                                    },
                                }
                            ],
                        },
                        "finish_reason": None,
                    }
                ],
            },
            {
                **common,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
            },
        ]
    tool_results = {
        message.get("tool_call_id"): message.get("content") for message in messages if message.get("role") == "tool"
    }
    parent = (
        "DETERMINISTIC_SUBAGENT_PARENT:" in serialized_messages
        and "DETERMINISTIC_SUBAGENT_CHILD" not in serialized_messages
    )
    observation = "SUBAGENT_OBSERVATION_GATE:" in serialized_messages
    waiting_call = None
    if parent and tool_results:
        starts = ["call-subagent-slow", "call-subagent-start"] if observation else ["call-subagent-start"]
        waiting_call = next((call for call in starts if f"await-{call}" not in tool_results), None)
    if tool_results and waiting_call is None:
        return [
            {
                **common,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": EXPECTED_OUTPUT},
                        "finish_reason": None,
                    }
                ],
            },
            {
                **common,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
            },
        ]

    large_result = LARGE_TOOL_RESULT_MARKER in serialized_messages
    tool_call_id = LARGE_TOOL_CALL_ID if large_result else EXPECTED_TOOL_CALL_ID
    tool_name = "execute" if large_result else EXPECTED_PRELOADED_TOOL
    if waiting_call:
        started = json.loads(tool_results[waiting_call])
        tool_call_id, tool_name = f"await-{waiting_call}", "subagent_await"
        tool_arguments = json.dumps({"run_id": started["run_id"]})
    elif "DETERMINISTIC_SUBAGENT_CHILD" in serialized_messages:
        tool_call_id, tool_name = "call-subagent-write", "write_file"
        path = re.search(r'SUBAGENT_PATH:(/[^\s"\\]+)', serialized_messages).group(1)
        tool_arguments = json.dumps({"file_path": path, "content": "subagent write verified"})
    elif "DETERMINISTIC_SUBAGENT_PARENT:" in serialized_messages:
        tool_call_id, tool_name = "call-subagent-start", "subagent_start"
        slug = re.search(r"DETERMINISTIC_SUBAGENT_PARENT:([\w-]+)", serialized_messages).group(1)
        description = next(message["content"] for message in reversed(messages) if message.get("role") == "user")
        tool_arguments = json.dumps({"subagent_slug": slug, "description": description})
    elif large_result:
        tool_arguments = json.dumps({"command": "yes X | head -c 13000"})
    elif TOOL_ERROR_MARKER in serialized_messages:
        tool_arguments = "{}"
    else:
        tool_arguments = '{"filepaths": []}'

    payloads = [
        {
            **common,
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": tool_call_id,
                                "type": "function",
                                "function": {
                                    "name": tool_name,
                                    "arguments": tool_arguments,
                                },
                            }
                        ],
                    },
                    "finish_reason": None,
                }
            ],
        },
        {
            **common,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10},
        },
    ]

    if parent and observation and not tool_results:
        args = json.loads(tool_arguments)
        args["description"] += " SUBAGENT_SLOW"
        payloads[0]["choices"][0]["delta"]["tool_calls"].append(
            {
                "index": 1,
                "id": "call-subagent-slow",
                "type": "function",
                "function": {"name": "subagent_start", "arguments": json.dumps(args)},
            }
        )
    return payloads


class ReplayHandler(BaseHTTPRequestHandler):
    """提供测试所需的模型回放与系统科研上下文接口。"""

    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == f"{PLANE_FIXTURE_PATH}/context/":
            if self._valid_plane_context():
                self._write_json(200, {"context": PLANE_FIXTURE_CONTEXT})
            else:
                self._write_json(401, {"error": "invalid_context_credentials"})
            return
        if parsed.path == "/release-subagent":
            token = parse_qs(parsed.query).get("token", [""])[0]
            with BLOCKING_REQUEST_TOKENS_LOCK:
                SUBAGENT_GATES.setdefault(token, Event()).set()
            self._write_json(200, {"released": True})
            return
        if parsed.path == "/health":
            self._write_json(200, {"status": "ok"})
            return
        if parsed.path == "/blocking-started":
            token = (parse_qs(parsed.query).get("token") or [""])[0]
            with BLOCKING_REQUEST_TOKENS_LOCK:
                started = token in BLOCKING_REQUEST_TOKENS
            self._write_json(200, {"started": started})
            return
        self._write_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        mcp = self.path == f"{PLANE_FIXTURE_PATH}/agent-access/mcp/"
        if not mcp and self.path.rstrip("/") != "/v1/chat/completions":
            self._write_json(404, {"error": "not_found"})
            return

        try:
            length = int(self.headers.get("content-length", "0"))
            request = json.loads(self.rfile.read(length) or b"{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            self._write_json(400, {"error": "invalid_json"})
            return

        if mcp:
            self._plane_fixture_mcp(request)
            return

        request_error = validate_request(self.headers.get("authorization"), request)
        if request_error:
            self._write_json(422, {"error": request_error})
            return

        messages = request["messages"]
        serialized_messages = json.dumps(messages, ensure_ascii=False)
        if "DETERMINISTIC_RATE_LIMIT" in serialized_messages:
            last_user = max(index for index, message in enumerate(messages) if message.get("role") == "user")
            messages = [message for message in messages[:last_user] if message.get("role") == "system"] + messages[
                last_user:
            ]
            is_parent = (
                "DETERMINISTIC_SUBAGENT_PARENT:" in serialized_messages
                and "DETERMINISTIC_SUBAGENT_CHILD" not in serialized_messages
            )
            has_tool_result = any(message.get("role") == "tool" for message in messages)
            if not is_parent and (has_tool_result or "RATE_LIMIT_FIRST_CALL" in serialized_messages):
                self._write_json(
                    429,
                    {"error": {"message": "DETERMINISTIC_RATE_LIMIT exhausted", "type": "rate_limit_error"}},
                )
                return
        gate = re.search(r"SUBAGENT_OBSERVATION_GATE:([0-9a-f-]+)", serialized_messages)
        if gate and "DETERMINISTIC_SUBAGENT_CHILD" in serialized_messages and "SUBAGENT_SLOW" in serialized_messages:
            with BLOCKING_REQUEST_TOKENS_LOCK:
                event = SUBAGENT_GATES.setdefault(gate.group(1), Event())
            if not event.wait(60):
                self._write_json(504, {"error": "subagent_gate_timeout"})
                return
        blocking_match = re.search(rf"{BLOCK_BEFORE_RESPONSE_MARKER}:([0-9a-f-]+)", serialized_messages)
        model = str(request["model"])
        payloads = _stream_payloads(model, messages)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        if blocking_match:
            self.wfile.write(f"data: {json.dumps(payloads.pop(0))}\n\n".encode())
            self.wfile.flush()
            with BLOCKING_REQUEST_TOKENS_LOCK:
                BLOCKING_REQUEST_TOKENS.add(blocking_match.group(1))
            time.sleep(60)
        for payload in payloads:
            self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True

    def _valid_plane_context(self) -> bool:
        """要求使用系统上下文的凭证和哈希，而不是普通 Bearer。"""
        return (
            self.headers.get("X-Research-Context-Token") == PLANE_FIXTURE_TOKEN
            and self.headers.get("X-Research-Context-Hash") == PLANE_FIXTURE_CONTEXT["context_hash"]
            and "Authorization" not in self.headers
        )

    def _plane_fixture_mcp(self, request: dict) -> None:
        """目录故意列出额外工具，实际只响应授权目标的只读调用。"""
        if not self._valid_plane_context():
            self._write_json(401, {"error": "invalid_context_credentials"})
            return
        method = request.get("method")
        if method == "tools/list":
            schema = {
                "type": "object",
                "properties": {"node_id": {"type": "string"}},
                "required": ["node_id"],
            }
            result = {
                "tools": [
                    {"name": name, "inputSchema": schema}
                    for name in ("list_research_node_tasks", "list_research_stage_tasks", "plane_create_task")
                ]
            }
        elif method == "tools/call" and request.get("params") == {
            "name": "list_research_node_tasks",
            "arguments": {"node_id": PLANE_FIXTURE_CONTEXT["target"]["chain_node_id"]},
        }:
            result = {"content": [{"type": "text", "text": '{"data":[{"id":"ci-authorized-task"}]}'}]}
        else:
            self._write_json(403, {"error": "outside_context_grant"})
            return
        self._write_json(200, {"jsonrpc": "2.0", "id": request.get("id"), "result": result})

    def log_message(self, format: str, *args: object) -> None:
        return

    def _write_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    ThreadingHTTPServer((args.host, args.port), ReplayHandler).serve_forever()


if __name__ == "__main__":
    main()
