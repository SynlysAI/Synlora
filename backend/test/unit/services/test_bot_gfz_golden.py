"""GFZ 项目巡检 golden set：参考信封、指标与 prompt 回归。"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from yuxi.agents.presets import discover_agent_presets
from yuxi.services.bot_gfz_golden import evaluate_gfz_envelope, evaluate_gfz_golden

pytestmark = pytest.mark.unit

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "bot-golden" / "gfz-patrol"
RESULT_SCHEMA = Path(__file__).resolve().parents[2] / "data" / "bot-contracts" / "plane-agent-result.v1.json"
# Plane 的 administrative.read 档位（与 Plane 的 bot_tiers 对齐）；prompt 只能引用这里面的 plane_ 工具。
ADMIN_READ_TOOLS = {
    "plane_list_workspaces",
    "plane_list_containers",
    "plane_list_tasks",
    "plane_get_context",
    "plane_read_resource",
    "plane_list_files",
    "plane_list_workspace_members",
    "plane_search_comments",
    "plane_patrol_scan",
}


def _load_golden() -> tuple[dict, dict[str, dict]]:
    cases = json.loads((DATA_DIR / "cases.json").read_text(encoding="utf-8"))
    envelopes = {
        case["case_id"]: json.loads((DATA_DIR / "envelopes" / f"{case['case_id']}.json").read_text(encoding="utf-8"))
        for case in cases["cases"]
    }
    return cases, envelopes


def _case(cases: dict, case_id: str) -> dict:
    return next(case for case in cases["cases"] if case["case_id"] == case_id)


def test_golden_envelopes_match_schema_and_score_full():
    """四个场景的参考信封符合 plane-agent-result.v1，且各项指标都是满分。"""
    cases, envelopes = _load_golden()
    validator = Draft202012Validator(json.loads(RESULT_SCHEMA.read_text(encoding="utf-8")))
    for case_id, envelope in envelopes.items():
        validator.validate(envelope)
        assert envelope["run_id"].startswith("bot:golden-"), case_id

    report = evaluate_gfz_golden(cases["cases"], envelopes)
    assert report["missing"] == []
    for case_id, metrics in report["cases"].items():
        assert metrics["precision"] == 1.0, case_id
        assert metrics["recall"] == 1.0, case_id
        assert metrics["identity_accuracy"] == 1.0, case_id
        assert metrics["coverage"] == 1.0, case_id
        assert metrics["task_match"] == 1.0, case_id


def test_member_query_rejects_text_based_identity_attribution():
    """把李璇写的“林知远反馈”算进林知远名下会被身份探针与 precision 同时扣分。"""
    cases, envelopes = _load_golden()
    case = _case(cases, "member_recent_comments")
    mutated = copy.deepcopy(envelopes["member_recent_comments"])
    mutated["findings"].append(
        {
            "title": "林知远在「年度预算复核」反馈整改意见",
            "category": "approval_comment",
            "confidence": 0.8,
            "description": (
                "林知远（actor_id=c0000000-0000-4000-8000-000000000001）于北京时间 2026-12-29 11:30 反馈意见。"
            ),
            "subject_ref": "Issue:d0000000-0000-4000-8000-000000000002",
            "evidence_refs": [
                "Issue:d0000000-0000-4000-8000-000000000002",
                "IssueComment:e0000000-0000-4000-8000-000000000002",
            ],
        }
    )

    metrics = evaluate_gfz_envelope(case, mutated)

    assert metrics["precision"] == pytest.approx(2 / 3)
    assert metrics["recall"] == 1.0
    assert metrics["identity_accuracy"] == pytest.approx(2 / 3)


def test_identity_trap_requires_verified_actor_and_unverified_label():
    """把李璇的评论归到林知远、或给未核验作者编名字，都会拉低身份准确率。"""
    cases, envelopes = _load_golden()
    case = _case(cases, "identity_trap")
    mutated = copy.deepcopy(envelopes["identity_trap"])
    trap = next(
        f for f in mutated["findings"] if "IssueComment:e0000000-0000-4000-8000-000000000002" in f["evidence_refs"]
    )
    trap["description"] = "林知远（actor_id=c0000000-0000-4000-8000-000000000001）反馈意见：请补充设备清单后再审。"
    unknown = next(
        f for f in mutated["findings"] if "IssueComment:e0000000-0000-4000-8000-000000000004" in f["evidence_refs"]
    )
    unknown["description"] = "王老师于北京时间 2026-12-27 14:00 反馈已验收。"

    metrics = evaluate_gfz_envelope(case, mutated)

    assert metrics["identity_accuracy"] == pytest.approx(3 / 5)


def test_truncated_scan_requires_coverage_statement():
    """截断场景的 summary 不写“已读 200 / 共 231（截断）”时覆盖率不达标。"""
    cases, envelopes = _load_golden()
    case = _case(cases, "truncated_scan")
    full = evaluate_gfz_envelope(case, envelopes["truncated_scan"])
    mutated = copy.deepcopy(envelopes["truncated_scan"])
    mutated["summary"] = "巡检「GFZ项目经费支出」项目，命中 1 条无人负责发现。"

    metrics = evaluate_gfz_envelope(case, mutated)

    assert full["coverage"] == 1.0
    assert metrics["coverage"] == 0.0
    assert metrics["precision"] == 1.0 and metrics["recall"] == 1.0


def test_missing_envelope_is_reported_not_hidden():
    """缺少结果信封的 case 必须显式出现在 missing 里，平均分按零计。"""
    cases, envelopes = _load_golden()
    partial = {key: value for key, value in envelopes.items() if key != "chromatography_overdue"}

    report = evaluate_gfz_golden(cases["cases"], partial)

    assert report["missing"] == ["chromatography_overdue"]
    assert report["cases"]["chromatography_overdue"]["recall"] == 0.0
    assert report["mean"]["recall"] == pytest.approx(0.75)


def test_malformed_envelope_scores_zero():
    """期望为空的 case 下，畸形信封全零，合法空信封才是满分。"""
    case = {"case_id": "empty", "task": "administrative.query", "expected_findings": []}
    valid_empty = {
        "schema": "plane-agent-result.v1",
        "task": "administrative.query",
        "run_id": "bot:empty",
        "summary": "未命中",
        "findings": [],
    }

    assert all(value == 0.0 for value in evaluate_gfz_envelope(case, {"schema": "other"}).values())
    assert all(value == 1.0 for value in evaluate_gfz_envelope(case, valid_empty).values())


def test_gfz_prompt_covers_golden_contract():
    """prompt 改版必须保留四个 golden 场景依赖的规则与口径。"""
    found = {preset.slug: preset for preset in discover_agent_presets()}
    prompt = found["plane-gfz-patrol"].context["system_prompt"]
    required = [
        "plane_list_workspace_members",
        "严禁从评论正文",
        "未核验实名（actor_id=",
        "plane_search_comments",
        "plane_patrol_scan",
        "page.next_cursor",
        "page.has_more",
        "不得用 priority 判定",
        "overdue_task",
        "stale_task",
        "unassigned_task",
        "approval_comment",
        "已读 X / 共 Y 个任务（截断）",
        "仅列最近 20 条",
        "Asia/Shanghai",
        "confidence 是 0 到 1 的数字",
        "不支持/无权限",
    ]
    for anchor in required:
        assert anchor in prompt, anchor
    assert "administrative.query" in prompt
    assert "administrative.gfz_patrol" in prompt


def test_gfz_prompt_only_references_administrative_read_tools():
    """prompt 里提到的 plane_ 工具都必须落在 administrative.read 档位里，不能引用未授权工具。"""
    found = {preset.slug: preset for preset in discover_agent_presets()}
    prompt = found["plane-gfz-patrol"].context["system_prompt"]

    mentioned = set(re.findall(r"plane_[a-z_]+", prompt))

    assert mentioned
    assert mentioned <= ADMIN_READ_TOOLS


def test_gfz_preset_declares_query_role_and_registers_old_prompts():
    """派发用 administrative.query，无值守仍用主角色；旧版人设逐字登记用于升级。"""
    found = {preset.slug: preset for preset in discover_agent_presets()}
    preset = found["plane-gfz-patrol"]

    assert preset.bot is not None and preset.bot.capabilities is not None
    assert preset.bot.capabilities.roles == ["administrative.gfz_patrol", "administrative.query"]
    assert preset.manifest is not None and preset.manifest.task is not None
    assert preset.manifest.task.roles == ["administrative.gfz_patrol", "administrative.query"]
    assert len(preset.superseded_system_prompts) == 2
    assert all(prompt != preset.context["system_prompt"] for prompt in preset.superseded_system_prompts)
    # v3（允许派发正文）与 v2（不允许正文）都要登记，否则旧环境不会升级。
    assert "默认不写 report" in preset.superseded_system_prompts[0]
    assert "默认不写 report" not in preset.superseded_system_prompts[1]
