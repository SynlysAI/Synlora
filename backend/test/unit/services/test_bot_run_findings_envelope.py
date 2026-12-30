"""findings 结果信封的代码层规范化：把旧人设造成的口径漂移收敛到 plane-agent-result.v1。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from yuxi.services.bot_run_service import normalize_findings_envelope

pytestmark = pytest.mark.unit

RESULT_SCHEMA = Path(__file__).resolve().parents[2] / "data" / "bot-contracts" / "plane-agent-result.v1.json"


def _envelope(**changes) -> dict:
    value = {
        "schema": "plane-agent-result.v1",
        "task": "administrative.gfz_patrol",
        "run_id": "bot:item-1",
        "summary": "巡检了 1 个项目。",
        "findings": [
            {
                "title": "「色谱柱采购审批」逾期",
                "category": "overdue_task",
                "confidence": 0.9,
                "description": "target_date 已过。",
                "subject_ref": "Issue:11111111-1111-4111-8111-111111111111",
                "evidence_refs": ["Issue:11111111-1111-4111-8111-111111111111"],
            }
        ],
    }
    value.update(changes)
    return value


def _assert_contract(envelope: dict) -> None:
    Draft202012Validator(json.loads(RESULT_SCHEMA.read_text(encoding="utf-8"))).validate(envelope)


def test_valid_envelope_is_kept():
    envelope = _envelope()

    assert normalize_findings_envelope(envelope) == envelope


def test_expected_run_id_and_allowed_tasks_bind_to_item():
    """信封的 run_id 必须属于当前事项、task 必须属于实例声明角色。"""
    envelope = _envelope()

    assert (
        normalize_findings_envelope(
            envelope,
            expected_run_id="bot:item-1",
            allowed_tasks={"administrative.gfz_patrol", "administrative.query"},
        )
        == envelope
    )
    assert normalize_findings_envelope(envelope, expected_run_id="bot:other") is None
    assert normalize_findings_envelope(envelope, allowed_tasks={"administrative.query"}) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("high", 0.9),
        ("MEDIUM", 0.6),
        ("low", 0.3),
        ("0.75", 0.75),
        (0, 0.0),
        (1, 1.0),
        (2.5, 1.0),
        (-1, 0.0),
    ],
)
def test_confidence_drift_is_normalized(raw, expected):
    """文字置信度、数字字符串与越界数字都归一成 0~1 的数字，Plane 读取方才能接收。"""
    envelope = _envelope()
    envelope["findings"][0]["confidence"] = raw

    normalized = normalize_findings_envelope(envelope)

    assert normalized is not None
    assert normalized["findings"][0]["confidence"] == expected
    _assert_contract(normalized)


def test_missing_or_unparseable_confidence_defaults_to_medium():
    """缺置信度或写成 “very high” 时按中等 0.5 处理，不丢整条 finding。"""
    for value in (None, "very high", True):
        envelope = _envelope()
        envelope["findings"][0].pop("confidence", None)
        if value is not None:
            envelope["findings"][0]["confidence"] = value

        normalized = normalize_findings_envelope(envelope)

        assert normalized is not None
        assert normalized["findings"][0]["confidence"] == 0.5


def test_object_evidence_refs_are_reduced_and_deduplicated():
    envelope = _envelope()
    envelope["findings"][0]["evidence_refs"] = [
        {"object_type": "Issue", "id": "11111111-1111-4111-8111-111111111111"},
        "Issue:11111111-1111-4111-8111-111111111111",
        {"object_type": "IssueComment", "id": "22222222-2222-4222-8222-222222222222"},
        "https://plane.example.test/x/" + "a" * 600,
        {"object_type": "", "id": "ignored"},
    ]

    normalized = normalize_findings_envelope(envelope)

    assert normalized is not None
    refs = normalized["findings"][0]["evidence_refs"]
    assert refs[0] == "Issue:11111111-1111-4111-8111-111111111111"
    assert refs[1] == "IssueComment:22222222-2222-4222-8222-222222222222"
    assert len(refs) == 3 and len(refs[2]) == 500
    _assert_contract(normalized)


def test_finding_without_title_or_evidence_is_dropped():
    envelope = _envelope()
    envelope["findings"] = [
        {"title": "", "evidence_refs": ["Issue:11111111-1111-4111-8111-111111111111"], "confidence": 0.9},
        {"title": "没有证据的结论", "evidence_refs": [], "confidence": 0.9},
        {"title": "有证据的结论", "evidence_refs": ["Issue:11111111-1111-4111-8111-111111111111"], "confidence": 0.9},
    ]

    normalized = normalize_findings_envelope(envelope)

    assert normalized is not None
    assert [finding["title"] for finding in normalized["findings"]] == ["有证据的结论"]


def test_all_invalid_findings_fail_closed():
    """原始 findings 非空却一条都留不下时必须判无效，而不是悄悄变成“未命中”。"""
    envelope = _envelope(findings=[{"title": "没有证据", "evidence_refs": [], "confidence": 0.9}])

    assert normalize_findings_envelope(envelope) is None


def test_unknown_fields_are_dropped_and_limits_applied():
    envelope = _envelope()
    envelope["reply"] = "多余顶层字段"
    envelope["summary"] = "长" * 2500
    envelope["findings"][0]["debug"] = {"trace": "x"}
    envelope["findings"][0]["title"] = "标题" * 200
    envelope["findings"][0]["description"] = "说明" * 1500
    envelope["findings"][0]["subject_ref"] = "Issue:" + "b" * 300
    envelope["findings"][0]["category"] = "c" * 100

    normalized = normalize_findings_envelope(envelope)

    assert normalized is not None
    assert set(normalized) == {"schema", "task", "run_id", "summary", "findings"}
    assert len(normalized["summary"]) == 2000
    finding = normalized["findings"][0]
    assert "debug" not in finding
    assert len(finding["title"]) == 200
    assert len(finding["description"]) == 2000
    assert len(finding["subject_ref"]) == 160
    assert len(finding["category"]) == 64
    _assert_contract(normalized)


def test_report_is_kept_when_well_formed_and_dropped_otherwise():
    envelope = _envelope(report={"markdown": "## 结论"})
    assert normalize_findings_envelope(envelope)["report"] == {"markdown": "## 结论"}

    broken = _envelope(report={"markdown": 1, "html": "<p/>"})
    assert "report" not in normalize_findings_envelope(broken)


@pytest.mark.parametrize(
    "changes",
    [
        {"findings": "不是数组"},
        {"data": {"k": 1}},
        {"summary": None},
        {"task": ""},
        {"run_id": "bad id"},
        {"run_id": "x" * 200},
    ],
)
def test_structurally_invalid_envelopes_return_none(changes):
    assert normalize_findings_envelope(_envelope(**changes)) is None


def test_role_less_custom_bot_slug_is_a_valid_task_key():
    """没有声明角色的自建 Bot 用 slug 作任务键（可含连字符），Plane 读取方按信封自身比对 task。"""
    envelope = _envelope(task="my-patrol", run_id="bot:item-1")

    normalized = normalize_findings_envelope(envelope, expected_run_id="bot:item-1", allowed_tasks={"my-patrol"})

    assert normalized is not None
    assert normalized["task"] == "my-patrol"
