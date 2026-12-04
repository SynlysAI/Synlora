"""确定性模型替身的协议拒绝条件。"""

import json

import pytest

from test.support import openai_replay_server as replay

validate_request = replay.validate_request


@pytest.mark.parametrize(
    ("authorization", "change", "expected_error"),
    [
        (None, {}, "invalid_authorization"),
        ("Bearer ci-replay-key", {"model": "other-model"}, "invalid_model"),
        ("Bearer ci-replay-key", {"stream": False}, "stream_required"),
        ("Bearer ci-replay-key", {"messages": [{"role": "user", "content": "wrong"}]}, "expected_input_missing"),
        (
            "Bearer ci-replay-key",
            {"messages": [{"role": "user", "content": "DETERMINISTIC_AGENT_E2E_OK"}]},
            "preloaded_skill_missing",
        ),
        ("Bearer ci-replay-key", {"tools": []}, "preloaded_tool_missing"),
    ],
)
def test_replay_rejects_invalid_model_contract(authorization, change, expected_error):
    """模型替身必须拒绝未经过预期适配层的请求。"""
    body = {
        "model": "deterministic-chat",
        "stream": True,
        "messages": [
            {"role": "system", "content": "# 图片生成技能"},
            {"role": "user", "content": "DETERMINISTIC_AGENT_E2E_OK"},
        ],
        "tools": [{"type": "function", "function": {"name": "present_artifacts"}}],
    }
    assert validate_request(authorization, {**body, **change}) == expected_error


def test_replay_rejects_unexpected_tool_result():
    """工具结果与 replay 剧本不一致时拒绝继续。"""
    body = {
        "model": "deterministic-chat",
        "stream": True,
        "messages": [
            {"role": "system", "content": "# 图片生成技能"},
            {"role": "user", "content": "DETERMINISTIC_AGENT_E2E_OK"},
            {"role": "tool", "tool_call_id": "call-preloaded-tool", "content": "unexpected result"},
        ],
        "tools": [{"type": "function", "function": {"name": "present_artifacts"}}],
    }
    assert validate_request("Bearer ci-replay-key", body) == "tool_execution_result_missing"


def _plane_body(marker: str, tool_names: list[str]) -> dict:
    return {
        "model": "deterministic-chat",
        "stream": True,
        "messages": [{"role": "user", "content": marker}],
        "tools": [{"type": "function", "function": {"name": name}} for name in tool_names],
    }


def test_replay_enforces_plane_judge_zero_capability_and_streams_judgement():
    """JUDGE 剧本拒绝提问/子智能体工具，合法请求返回固定判定 JSON。"""
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_AUTOMATION_E2E", ["ask_user_question"])) == (
        "plane_judge_tool_policy_violation"
    )
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_AUTOMATION_E2E", ["read_file"])) is None
    payloads = replay._stream_payloads("deterministic-chat", [{"role": "user", "content": "PLANE_AUTOMATION_E2E"}])
    content = payloads[0]["choices"][0]["delta"]["content"]
    assert json.loads(content)["evidence_refs"] == [{"kind": "task", "id": "task-e2e-1"}]
    assert payloads[-1]["choices"][0]["finish_reason"] == "stop"


def test_replay_interrupt_script_requires_ask_tool_and_emits_tool_call():
    """中断剧本必须有 ask_user_question 工具，并流式返回该工具调用。"""
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_INTERRUPT_E2E", ["read_file"])) == (
        "plane_ask_tool_missing"
    )
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_INTERRUPT_E2E", ["ask_user_question"])) is None
    payloads = replay._stream_payloads("deterministic-chat", [{"role": "user", "content": "PLANE_INTERRUPT_E2E"}])
    call = payloads[0]["choices"][0]["delta"]["tool_calls"][0]
    assert call["function"]["name"] == "ask_user_question"
    assert json.loads(call["function"]["arguments"])["questions"][0]["question_id"] == "q-e2e"
