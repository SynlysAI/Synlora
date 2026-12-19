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
# Plane 数据热区 E2E：工作区级上下文 + 统一 MCP 假端点（/api/mcp/）
PLANE_DATA_MARKER = "PLANE_DATA_HEAT_E2E"
PLANE_DATA_TOOL_ID = "call-plane-data-asset"
PLANE_DATA_WORKSPACE_ID = "5b1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a"
PLANE_DATA_WORKSPACE_SLUG = "ci-data-heat"
PLANE_DATA_CONTEXT_PATH = f"/api/research/workspaces/{PLANE_DATA_WORKSPACE_SLUG}"
PLANE_DATA_CONTEXT_TOKEN = "ci-data-context-token"
PLANE_DATA_MCP_TOKEN = "pum-ci-data-heat"
PLANE_DATA_MCP_PATH = "/api/mcp/"
PLANE_DATA_ASSET_REVISION_ID = "6f1f6f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a"
PLANE_DATA_SNAPSHOT_ID = "7a1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a"
PLANE_DATA_CHAIN_ID = "8a1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a"
PLANE_DATA_TREE_VERSION = 3
PLANE_DATA_READ_TOOLS = (
    "plane_get_workspace_tree",
    "plane_search_data",
    "plane_get_data_asset",
    "plane_get_data_coverage",
)
# 只允许服务端回流调用，不得出现在 Agent 工具面
PLANE_DATA_WRITE_TOOLS = ("plane_record_data_citation", "plane_create_data_product")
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
    "policy": {
        "policy_id": "automation:research_alert.action_match",
        "allowed_tools": ["list_research_node_tasks"],
    },
}
PLANE_DATA_CONTEXT = {
    "schema_version": "plane-agent-context.v3",
    "issuer": PLANE_FIXTURE_ORIGIN,
    "context_id": "ci-data-context",
    "context_hash": "ci-data-context-hash",
    "target": {
        "type": "WORKSPACE",
        "workspace_id": PLANE_DATA_WORKSPACE_ID,
        "workspace_slug": PLANE_DATA_WORKSPACE_SLUG,
    },
    "subject": {
        "scope_kind": "DELEGATED",
        "plane_user_id": "c5e3c848-aae9-4b58-ad84-5a673fac41e2",
        "delegated_subject": "",
    },
    "policy": {"allowed_tools": list(PLANE_DATA_READ_TOOLS)},
}
# Plane 数据热区 E2E：读到资产后给出固定结论
PLANE_DATA_OUTPUT = "已基于 1 个数据资产完成分析。"
PLANE_DATA_MCP_CALLS: list[dict] = []
PLANE_DATA_MCP_LOCK = Lock()
PLANE_DATA_FAIL_WRITES = False
# Plane 提案 E2E：Agent 提交提案后停下，执行只由提案卡触发
PLANE_PROPOSAL_MARKER = "PLANE_PROPOSAL_E2E"
PLANE_PROPOSAL_TOOL_ID = "call-plane-proposal"
PLANE_PROPOSAL_OUTPUT = "已提交提案，等待你确认后执行。"
PLANE_PROPOSAL_SLUG = "ci-data-proposal"
PLANE_PROPOSAL_CONTEXT_PATH = f"/api/research/workspaces/{PLANE_PROPOSAL_SLUG}"
PLANE_PROPOSAL_CONTEXT_TOKEN = "ci-proposal-context-token"
PLANE_PROPOSAL_OPERATION_ID = "7c1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a"
PLANE_PROPOSAL_NODE_ID = "8c1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a"
PLANE_PROPOSAL_PAYLOAD = {"title": "补传阶段 07 原始数据", "instruction": "上传两份原始数据并关联实验"}
PLANE_PROPOSAL_TOOLS = ("plane_prepare_research_operation", "plane_execute_research_operation")
PLANE_PROPOSAL_CONTEXT = {
    "schema_version": "plane-agent-context.v3",
    "issuer": PLANE_FIXTURE_ORIGIN,
    "context_id": "ci-proposal-context",
    "context_hash": "ci-proposal-context-hash",
    "target": {
        "type": "WORKSPACE",
        "workspace_id": PLANE_DATA_WORKSPACE_ID,
        "workspace_slug": PLANE_PROPOSAL_SLUG,
    },
    "subject": {
        "scope_kind": "DELEGATED",
        "plane_user_id": "c5e3c848-aae9-4b58-ad84-5a673fac41e2",
        "delegated_subject": "",
    },
    "policy": {"allowed_tools": [*PLANE_DATA_READ_TOOLS, *PLANE_PROPOSAL_TOOLS]},
}
PLANE_PROPOSAL_OPERATION = {
    "schema_version": "unified-mcp.v1",
    "operation_id": PLANE_PROPOSAL_OPERATION_ID,
    "node_id": PLANE_PROPOSAL_NODE_ID,
    "stage_id": None,
    "stage_code": None,
    "chain_id": PLANE_DATA_CHAIN_ID,
    "action": "create_task",
    "payload": PLANE_PROPOSAL_PAYLOAD,
    "source_refs": [],
    "preconditions": {"chain": "digest"},
    "target": {},
    "proposal_hash": "ci-proposal-hash",
    "agent_label": "ci-proposal-agent",
    "status": "PROPOSED",
    "expires_at": "2099-12-12T13:00:00+00:00",
    "result": None,
    "effects": "Changes one target; records Agent provenance and audit.",
    "confirmation_mode": "agent_client",
    "review_path": "/ci-data-proposal/research/chains/x/",
    "domain": "research",
    "object_type": "ResearchAgentOperation",
    "id": PLANE_PROPOSAL_OPERATION_ID,
    "parent": {
        "domain": "research",
        "object_type": "ResearchChainNode",
        "workspace_slug": PLANE_PROPOSAL_SLUG,
        "id": PLANE_PROPOSAL_NODE_ID,
    },
    "name": "create_task",
    "url": f"{PLANE_FIXTURE_ORIGIN}/ci-data-proposal/research/chains/x/",
    "allowed_actions": ["get_research_operation", "execute_research_operation"],
    "execution_mode": "proposal",
}
# Plane 科研自动化 E2E：JUDGE 智能体按 plane-agent-result.v1 信封返回的固定判定
PLANE_JUDGE_OUTPUT = json.dumps(
    {
        "schema": "plane-agent-result.v1",
        "task": "research_alert.action_match",
        "run_id": "automation:plane-e2e",
        "summary": "行动项 due_at 已过且无提交记录",
        "findings": [
            {
                "title": "行动项逾期",
                "description": "行动项 due_at 已过且无提交记录",
                "subject_ref": "task:task-e2e-1",
                "evidence_refs": ["task:task-e2e-1"],
                "confidence": 0.92,
                "category": "deadline_conflict",
            }
        ],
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


def _joint_envelope_ids(messages: list[dict]) -> tuple[str, str]:
    """从带信封的联调提示词里取 task 与 run_id，供结果信封原样回传。"""
    prompt = next(
        str(item["content"])
        for item in reversed(messages)
        if item.get("role") == "user" and PLANE_JOINT_MARKER in str(item.get("content"))
    )
    try:
        envelope = json.loads(prompt.split("plane-agent-task.v1 任务信封：\n", 1)[1].split("\n只读科研事实", 1)[0])
        return envelope["task"], envelope["run_id"]
    except (IndexError, KeyError, ValueError):
        return "research_alert.action_match", "automation:joint-replay"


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
    if PLANE_DATA_MARKER in serialized_messages:
        # 数据热区剧本：Agent 工具面必须有只读数据工具；写工具只允许服务端回流调用
        exposed = {
            item.get("function", {}).get("name")
            for item in request.get("tools") or []
            if isinstance(item, dict) and isinstance(item.get("function"), dict)
        }
        if "plane_get_data_asset" not in exposed:
            return "plane_data_tool_missing"
        if exposed & set(PLANE_DATA_WRITE_TOOLS):
            return "plane_data_write_tool_leaked"
        return None
    if PLANE_PROPOSAL_MARKER in serialized_messages:
        # 提案卡：Agent 能提交提案，但拿不到执行工具
        exposed = {
            item.get("function", {}).get("name")
            for item in request.get("tools") or []
            if isinstance(item, dict) and isinstance(item.get("function"), dict)
        }
        if "plane_prepare_research_operation" not in exposed:
            return "plane_proposal_tool_missing"
        if "plane_execute_research_operation" in exposed:
            return "plane_proposal_execute_leaked"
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
            task, run_id = _joint_envelope_ids(messages)
            mismatch = facts["title"].endswith("mismatch")
            verdict = {
                "schema": "plane-agent-result.v1",
                "task": task,
                "run_id": run_id,
                "summary": "确定性回放已核对授权行动项",
                "findings": (
                    [
                        {
                            "title": "行动项与阶段要求不匹配",
                            "description": "确定性回放已核对授权行动项",
                            "subject_ref": facts["evidence_ref"],
                            "evidence_refs": [facts["evidence_ref"]],
                            "confidence": 0.92,
                            "category": "deadline_conflict",
                        }
                    ]
                    if mismatch
                    else []
                ),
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
    if PLANE_PROPOSAL_MARKER in serialized_messages:
        last_user = max(index for index, item in enumerate(messages) if item.get("role") == "user")
        proposed = any(
            item.get("role") == "tool" and item.get("tool_call_id") == PLANE_PROPOSAL_TOOL_ID
            for item in messages[last_user + 1 :]
        )
        if proposed:
            delta = {"role": "assistant", "content": PLANE_PROPOSAL_OUTPUT}
            reason = "stop"
        else:
            delta = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": PLANE_PROPOSAL_TOOL_ID,
                        "type": "function",
                        "function": {
                            "name": "plane_prepare_research_operation",
                            "arguments": json.dumps(
                                {
                                    "node": {
                                        "domain": "research",
                                        "object_type": "ResearchChainNode",
                                        "workspace_slug": PLANE_PROPOSAL_SLUG,
                                        "id": PLANE_PROPOSAL_NODE_ID,
                                    },
                                    "request_id": "ci-proposal-request",
                                    "action": "create_task",
                                    "payload": PLANE_PROPOSAL_PAYLOAD,
                                }
                            ),
                        },
                    }
                ],
            }
            reason = "tool_calls"
        return [
            {**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {
                **common,
                "choices": [{"index": 0, "delta": {}, "finish_reason": reason}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
            },
        ]
    if PLANE_DATA_MARKER in serialized_messages:
        # 只看当前这一轮：同一会话的后续 run 会带着上一轮的工具结果
        last_user = max(index for index, item in enumerate(messages) if item.get("role") == "user")
        tool_called = any(
            item.get("role") == "tool" and item.get("tool_call_id") == PLANE_DATA_TOOL_ID
            for item in messages[last_user + 1 :]
        )
        if tool_called:
            delta = {"role": "assistant", "content": PLANE_DATA_OUTPUT}
            reason = "stop"
        else:
            delta = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": PLANE_DATA_TOOL_ID,
                        "type": "function",
                        "function": {
                            "name": "plane_get_data_asset",
                            "arguments": json.dumps(
                                {
                                    "workspace_slug": PLANE_DATA_WORKSPACE_SLUG,
                                    "asset_revision_id": PLANE_DATA_ASSET_REVISION_ID,
                                }
                            ),
                        },
                    }
                ],
            }
            reason = "tool_calls"
        return [
            {**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {
                **common,
                "choices": [{"index": 0, "delta": {}, "finish_reason": reason}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
            },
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
        if parsed.path == f"{PLANE_DATA_CONTEXT_PATH}/context/":
            if self._valid_plane_data_context():
                self._write_json(200, {"context": PLANE_DATA_CONTEXT})
            else:
                self._write_json(401, {"error": "invalid_context_credentials"})
            return
        if parsed.path == f"{PLANE_PROPOSAL_CONTEXT_PATH}/context/":
            if (
                self.headers.get("X-Research-Context-Token") == PLANE_PROPOSAL_CONTEXT_TOKEN
                and self.headers.get("X-Research-Context-Hash") == PLANE_PROPOSAL_CONTEXT["context_hash"]
            ):
                self._write_json(200, {"context": PLANE_PROPOSAL_CONTEXT})
            else:
                self._write_json(401, {"error": "invalid_context_credentials"})
            return
        if parsed.path == "/plane-data-mcp/calls":
            with PLANE_DATA_MCP_LOCK:
                calls = [dict(item) for item in PLANE_DATA_MCP_CALLS]
            self._write_json(200, {"calls": calls})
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
        path = urlparse(self.path).path
        if path.rstrip("/") == PLANE_DATA_MCP_PATH.rstrip("/"):
            self._plane_data_mcp()
            return
        if path == "/plane-data-mcp/reset":
            global PLANE_DATA_FAIL_WRITES
            try:
                length = int(self.headers.get("content-length", "0"))
                reset_body = json.loads(self.rfile.read(length) or b"{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                reset_body = {}
            PLANE_DATA_FAIL_WRITES = bool(isinstance(reset_body, dict) and reset_body.get("fail_writes"))
            with PLANE_DATA_MCP_LOCK:
                PLANE_DATA_MCP_CALLS.clear()
            self._write_json(200, {"reset": True, "fail_writes": PLANE_DATA_FAIL_WRITES})
            return
        if not mcp and path != "/v1/chat/completions":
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

    def _valid_plane_data_context(self) -> bool:
        """数据热区上下文只认专用凭证与哈希。"""
        return (
            self.headers.get("X-Research-Context-Token") == PLANE_DATA_CONTEXT_TOKEN
            and self.headers.get("X-Research-Context-Hash") == PLANE_DATA_CONTEXT["context_hash"]
        )

    @staticmethod
    def _plane_data_tool_def(name: str) -> dict:
        text_prop = {"type": "string"}
        uuid_prop = {"type": "string", "format": "uuid"}
        catalog = {
            "plane_get_workspace_tree": {
                "type": "object",
                "properties": {
                    "workspace_slug": text_prop,
                    "scope": {"type": "string", "enum": ["mine", "mentoring", "group"]},
                    "tree_version": {"type": "integer", "minimum": 1},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 4, "default": 3},
                },
                "required": ["workspace_slug"],
            },
            "plane_search_data": {
                "type": "object",
                "properties": {"workspace_slug": text_prop, "query": text_prop},
                "required": ["workspace_slug"],
            },
            "plane_get_data_asset": {
                "type": "object",
                "properties": {"workspace_slug": text_prop, "asset_revision_id": uuid_prop},
                "required": ["workspace_slug", "asset_revision_id"],
            },
            "plane_get_data_coverage": {
                "type": "object",
                "properties": {"workspace_slug": text_prop, "scope": {"type": "string"}},
                "required": ["workspace_slug"],
            },
            "plane_record_data_citation": {
                "type": "object",
                "properties": {
                    "workspace_slug": text_prop,
                    "asset_revision_id": uuid_prop,
                    "source_type": text_prop,
                    "source_id": uuid_prop,
                    "run_id": text_prop,
                },
                "required": ["workspace_slug", "asset_revision_id", "source_type", "source_id"],
            },
            "plane_create_data_product": {
                "type": "object",
                "properties": {"workspace_slug": text_prop, "chain_id": uuid_prop, "title": text_prop},
                "required": ["workspace_slug", "chain_id", "title"],
            },
            "plane_prepare_research_operation": {
                "type": "object",
                "properties": {
                    "node": {
                        "type": "object",
                        "properties": {
                            "domain": {"type": "string"},
                            "object_type": {"type": "string"},
                            "workspace_slug": text_prop,
                            "id": uuid_prop,
                        },
                        "required": ["domain", "object_type", "workspace_slug", "id"],
                    },
                    "request_id": text_prop,
                    "action": {"type": "string", "enum": ["create_task"]},
                    "payload": {
                        "type": "object",
                        "properties": {"title": text_prop, "instruction": text_prop},
                        "required": ["title"],
                    },
                },
                "required": ["node", "request_id", "action", "payload"],
            },
            "plane_execute_research_operation": {
                "type": "object",
                "properties": {"workspace_slug": text_prop, "operation_id": uuid_prop},
                "required": ["workspace_slug", "operation_id"],
            },
        }
        schema = catalog.get(name) or {
            "type": "object",
            "properties": {"workspace_slug": text_prop},
            "required": ["workspace_slug"],
        }
        return {"name": name, "description": f"{name}（确定性回放）", "inputSchema": schema}

    @staticmethod
    def _plane_data_tree(arguments: dict) -> dict:
        root = f"workspace:{PLANE_DATA_WORKSPACE_ID}"
        chain = f"chain:{PLANE_DATA_CHAIN_ID}"
        asset = f"asset:{PLANE_DATA_ASSET_REVISION_ID}"
        return {
            "schema_version": "research-workspace-tree.v1",
            "workspace_id": PLANE_DATA_WORKSPACE_ID,
            "scope": str(arguments.get("scope") or "mine").upper(),
            "tree_version": PLANE_DATA_TREE_VERSION,
            "snapshot_id": PLANE_DATA_SNAPSHOT_ID,
            "acl_hash": "sha256:ci-data-acl",
            "generated_at": "2026-12-12T00:00:00+00:00",
            "counts": {"chains": 1, "nodes": 3, "assets": 1},
            "nodes": [
                {
                    "node_id": root,
                    "type": "WORKSPACE",
                    "plane_object": {"type": "WORKSPACE", "id": PLANE_DATA_WORKSPACE_ID},
                    "label": "CI Data Heat",
                    "parent_id": None,
                    "children": [chain],
                    "data": {"slug": PLANE_DATA_WORKSPACE_SLUG},
                },
                {
                    "node_id": chain,
                    "type": "CHAIN",
                    "plane_object": {"type": "RESEARCH_CHAIN", "id": PLANE_DATA_CHAIN_ID},
                    "label": "DH-A 可分析课题",
                    "parent_id": root,
                    "children": [asset],
                    "data": {
                        "asset_count": 1,
                        "tree_version": PLANE_DATA_TREE_VERSION,
                        "snapshot_id": PLANE_DATA_SNAPSHOT_ID,
                    },
                },
                {
                    "node_id": asset,
                    "type": "ASSET",
                    "plane_object": {"type": "DATA_ASSET", "id": PLANE_DATA_ASSET_REVISION_ID},
                    "label": "a1.pdf",
                    "parent_id": chain,
                    "children": [],
                    "data": {"asset_revision_id": PLANE_DATA_ASSET_REVISION_ID, "version": 1},
                },
            ],
        }

    @staticmethod
    def _plane_data_text(payload: dict, *, is_error: bool = False) -> dict:
        return {
            "isError": is_error,
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        }

    def _plane_data_tool_result(self, params: dict) -> dict:
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if name == "plane_get_workspace_tree":
            if arguments.get("tree_version") not in (None, PLANE_DATA_TREE_VERSION):
                return self._plane_data_text(
                    {
                        # 与 Plane 统一 MCP 的工具级错误信封一致：码在 error_code
                        "error_code": "workspace_tree_stale",
                        "message": "Tree version is stale; request the latest snapshot.",
                        "latest_tree_version": PLANE_DATA_TREE_VERSION,
                    },
                    is_error=True,
                )
            return self._plane_data_text({"data": self._plane_data_tree(arguments)})
        if name == "plane_get_data_asset":
            if arguments.get("asset_revision_id") != PLANE_DATA_ASSET_REVISION_ID:
                return self._plane_data_text({"code": "not_found", "message": "asset not found"}, is_error=True)
            return self._plane_data_text(
                {
                    "ok": True,
                    "data": {
                        "asset": {
                            "asset_revision_id": PLANE_DATA_ASSET_REVISION_ID,
                            "asset_version": 1,
                            "title": "a1.pdf",
                        }
                    },
                }
            )
        if name in PLANE_DATA_WRITE_TOOLS:
            return self._plane_data_text({"ok": True, "data": {"id": f"{name}-receipt"}})
        if name == "plane_prepare_research_operation":
            # 与 Plane 一致：工具结果就是提案投影本身
            return self._plane_data_text(PLANE_PROPOSAL_OPERATION)
        if name in {"plane_execute_research_operation", "plane_cancel_research_operation"}:
            status = "COMMITTED" if name == "plane_execute_research_operation" else "CANCELLED"
            return self._plane_data_text({**PLANE_PROPOSAL_OPERATION, "status": status})
        return self._plane_data_text({"code": "unsupported_tool", "message": name}, is_error=True)

    def _plane_data_mcp(self) -> None:
        """Plane 统一 MCP 假端点：只认线程凭证，记录每次调用供断言。"""
        global PLANE_DATA_FAIL_WRITES
        if self.headers.get("Authorization") != f"Bearer {PLANE_DATA_MCP_TOKEN}":
            self._write_json(401, {"error": "invalid_mcp_credentials"})
            return
        try:
            length = int(self.headers.get("content-length", "0"))
            request = json.loads(self.rfile.read(length) or b"{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            self._write_json(400, {"error": "invalid_json"})
            return
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        # 凭证在读完之后、回流之前失效：写调用被拒，读调用不受影响
        if (
            request.get("method") == "tools/call"
            and str(params.get("name") or "") in PLANE_DATA_WRITE_TOOLS
            and PLANE_DATA_FAIL_WRITES
        ):
            with PLANE_DATA_MCP_LOCK:
                PLANE_DATA_MCP_CALLS.append({"method": request.get("method"), "params": params, "failed": True})
            self._write_json(401, {"error": "invalid_mcp_credentials"})
            return
        with PLANE_DATA_MCP_LOCK:
            PLANE_DATA_MCP_CALLS.append({"method": request.get("method"), "params": params})
        envelope: dict = {"jsonrpc": "2.0", "id": request.get("id")}
        method = request.get("method")
        if method == "tools/list":
            envelope["result"] = {
                "tools": [
                    self._plane_data_tool_def(name)
                    for name in (*PLANE_DATA_READ_TOOLS, *PLANE_DATA_WRITE_TOOLS, *PLANE_PROPOSAL_TOOLS)
                ]
            }
        elif method == "tools/call":
            envelope["result"] = self._plane_data_tool_result(params)
        else:
            envelope["error"] = {"code": -32601, "message": "method not found"}
        self._write_json(200, envelope)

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
