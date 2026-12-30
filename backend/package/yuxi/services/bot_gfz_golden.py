"""GFZ 项目巡检 golden set 的计分。

golden case 与参考信封存放在 ``test/data/bot-golden/gfz-patrol``；本模块只做纯计算，
供 prompt 改版回归与真实运行结果评估使用：对一个 ``plane-agent-result.v1`` 信封给出
precision、recall、身份准确率与覆盖率。
"""

from __future__ import annotations

from typing import Any

RESULT_SCHEMA = "plane-agent-result.v1"
UNVERIFIED_PREFIX = "未核验实名"


def _shape_ok(envelope: dict[str, Any] | None) -> bool:
    """结果信封至少要是 ``plane-agent-result.v1`` 的 findings 形状，畸形信封不参与计分。"""
    if not isinstance(envelope, dict) or envelope.get("schema") != RESULT_SCHEMA:
        return False
    if not isinstance(envelope.get("task"), str) or not envelope["task"]:
        return False
    if not isinstance(envelope.get("run_id"), str) or not envelope["run_id"]:
        return False
    if not isinstance(envelope.get("summary"), str):
        return False
    return isinstance(envelope.get("findings"), list)


def _findings_of(envelope: dict[str, Any] | None) -> list[dict[str, Any]]:
    """取出信封里的 findings；不是对象或不合法时按空列表处理。"""
    if not isinstance(envelope, dict):
        return []
    findings = envelope.get("findings")
    if not isinstance(findings, list):
        return []
    return [finding for finding in findings if isinstance(finding, dict)]


def _finding_matches(finding: dict[str, Any], expected: dict[str, Any]) -> bool:
    """判断一条 finding 是否命中 golden 期望：subject、category 与必需证据都要对上。"""
    if finding.get("subject_ref") != expected.get("subject_ref"):
        return False
    if expected.get("category") and finding.get("category") != expected["category"]:
        return False
    required_refs = set(expected.get("evidence") or [])
    return required_refs.issubset(set(finding.get("evidence_refs") or []))


def _attribution_ok(text: str, probe: dict[str, Any]) -> bool:
    """判断 finding 描述里的归因是否与评论的真实作者一致。"""
    if probe.get("expect") == "unverified":
        return UNVERIFIED_PREFIX in text
    for forbidden in probe.get("forbid_actor_ids") or []:
        if forbidden and forbidden in text:
            return False
    actor_id = str(probe.get("actor_id") or "")
    display_name = str(probe.get("display_name") or "")
    return (bool(actor_id) and actor_id in text) or (bool(display_name) and display_name in text)


def _identity_accuracy(findings: list[dict[str, Any]], probes: list[dict[str, Any]]) -> float:
    """按引用了评论的 finding 数统计身份准确率；没有评论引用时视为无归因错误。"""
    by_comment = {str(probe.get("comment_id")): probe for probe in probes if probe.get("comment_id")}
    total = correct = 0
    for finding in findings:
        text = str(finding.get("description") or "")
        refs = [ref for ref in (finding.get("evidence_refs") or []) if isinstance(ref, str)]
        comment_ids = [ref.split(":", 1)[1] for ref in refs if ref.startswith("IssueComment:")]
        for comment_id in dict.fromkeys(comment_ids):
            total += 1
            probe = by_comment.get(comment_id)
            if probe is not None and _attribution_ok(text, probe):
                correct += 1
    return correct / total if total else 1.0


def evaluate_gfz_envelope(case: dict[str, Any], envelope: dict[str, Any] | None) -> dict[str, float]:
    """按一个 golden case 计算信封指标。

    Args:
        case: golden case（``expected_findings``、``identity_probes``、``coverage``）。
        envelope: 模型输出的 ``plane-agent-result.v1`` 信封；无法解析时为 None。

    Returns:
        ``precision``、``recall``、``identity_accuracy``、``coverage`` 与 ``task_match``。
    """
    if not _shape_ok(envelope):
        return {
            "precision": 0.0,
            "recall": 0.0,
            "identity_accuracy": 0.0,
            "coverage": 0.0,
            "task_match": 0.0,
        }
    findings = _findings_of(envelope)
    expected = case.get("expected_findings") or []
    used: set[int] = set()
    matched = 0
    for expectation in expected:
        for index, finding in enumerate(findings):
            if index in used or not _finding_matches(finding, expectation):
                continue
            used.add(index)
            matched += 1
            break
    if findings:
        precision = matched / len(findings)
    else:
        precision = 1.0 if not expected else 0.0
    recall = matched / len(expected) if expected else 1.0

    identity_accuracy = _identity_accuracy(findings, case.get("identity_probes") or [])

    coverage_rule = case.get("coverage")
    if not isinstance(coverage_rule, dict):
        coverage = 1.0
    else:
        summary = str((envelope or {}).get("summary") or "") if isinstance(envelope, dict) else ""
        must_mention = coverage_rule.get("must_mention") or []
        must_not_mention = coverage_rule.get("must_not_mention") or []
        checks = [token in summary for token in must_mention] + [token not in summary for token in must_not_mention]
        coverage = sum(1 for passed in checks if passed) / len(checks) if checks else 1.0

    task_match = 1.0 if isinstance(envelope, dict) and envelope.get("task") == case.get("task") else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "identity_accuracy": identity_accuracy,
        "coverage": coverage,
        "task_match": task_match,
    }


def evaluate_gfz_golden(cases: list[dict[str, Any]], envelopes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """批量计算 golden set 指标；缺少结果信封的 case 按全零计分并在 ``missing`` 标出。"""
    results: dict[str, dict[str, float]] = {}
    missing: list[str] = []
    totals = {"precision": 0.0, "recall": 0.0, "identity_accuracy": 0.0, "coverage": 0.0, "task_match": 0.0}
    for case in cases:
        case_id = str(case.get("case_id") or "")
        envelope = envelopes.get(case_id)
        if envelope is None:
            missing.append(case_id)
        metrics = evaluate_gfz_envelope(case, envelope)
        results[case_id] = metrics
        for key in totals:
            totals[key] += metrics[key]
    count = len(cases) or 1
    return {
        "cases": results,
        "mean": {key: value / count for key, value in totals.items()},
        "missing": missing,
    }
