"""按 golden set 评估 GFZ 项目巡检的结果信封（prompt 改版回归用）。

默认读取仓库内的 golden cases 与参考信封（参考信封自评只证明计分器自洽）；要验证真实
模型输出，用 ``--envelopes`` 指向运行导出的信封目录（文件名 ``<case_id>.json``）。
任一指标低于 ``--threshold`` 或有 case 缺信封时退出码为 1。

用法：
    python scripts/eval_gfz_golden.py
    python scripts/eval_gfz_golden.py --envelopes /tmp/gfz-envelopes --threshold 0.9
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
for import_path in (APP_ROOT, APP_ROOT / "package"):
    import_path_str = str(import_path)
    if import_path_str not in sys.path:
        sys.path.insert(0, import_path_str)

from yuxi.services.bot_gfz_golden import evaluate_gfz_golden  # noqa: E402

DEFAULT_CASES = APP_ROOT / "test" / "data" / "bot-golden" / "gfz-patrol" / "cases.json"
DEFAULT_ENVELOPES = APP_ROOT / "test" / "data" / "bot-golden" / "gfz-patrol" / "envelopes"
METRICS = ("precision", "recall", "identity_accuracy", "coverage", "task_match")


def _load_envelopes(directory: Path, case_ids: list[str]) -> dict[str, dict]:
    """读取目录里与 case 同名的结果信封；缺失的 case 留给报告标为 missing。"""
    envelopes: dict[str, dict] = {}
    for case_id in case_ids:
        path = directory / f"{case_id}.json"
        if path.is_file():
            envelopes[case_id] = json.loads(path.read_text(encoding="utf-8"))
    return envelopes


def main() -> int:
    """解析参数、打印指标；任一指标低于阈值时返回 1。"""
    parser = argparse.ArgumentParser(description="按 golden set 评估 GFZ 项目巡检的结果信封")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="golden cases.json 路径")
    parser.add_argument("--envelopes", type=Path, default=DEFAULT_ENVELOPES, help="结果信封目录")
    parser.add_argument("--threshold", type=float, default=1.0, help="每项指标的最低要求，默认 1.0")
    args = parser.parse_args()

    cases = json.loads(args.cases.read_text(encoding="utf-8"))["cases"]
    envelopes = _load_envelopes(args.envelopes, [str(case["case_id"]) for case in cases])
    report = evaluate_gfz_golden(cases, envelopes)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    failed = bool(report["missing"]) or any(
        metrics[key] < args.threshold for metrics in report["cases"].values() for key in METRICS
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
