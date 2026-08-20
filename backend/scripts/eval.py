"""评测脚本（M6 核心）：跑评测集 → 计算指标 → 输出报告 + 对比基线（回归）。

评测脚本只读不改产品逻辑：复用 executor.run_task / qc.check_citations /
writer.SECTION_TEMPLATE / rag 等模块，绝不改写产品代码。

用法（项目根执行）：
    python backend/scripts/eval.py --mock
    python backend/scripts/eval.py --mock --topics coze,trae
    python backend/scripts/eval.py --real                 # 需配置 DeepSeek Key
    python backend/scripts/eval.py --mock --baseline       # 与 eval/baseline.json 对比回归

也可在 backend/ 目录下用 `python -m scripts.eval --mock` 运行（等价）。

指标（全部程序化）：
  - 6 步覆盖完整率：sections 是否满足 PRD §3.4（每节 ≥1 有效引用 + 非「数据不足」）
  - 引用准确率：citation URL ∈ sources 表（validate_source_urls）
  - 幻觉率：qc.check_citations 的 no_source_assertions / total_assertions
  - 端到端成功率：任务到达 REVIEW/DONE/CONFIRMED 计数
  - 耗时：任务时长（对照人工基线）

门禁（PRD §1.6 目标线）：引用准确率≥90% | 幻觉率≤5% | 6 步覆盖≥5/6 | 成功率≥95%
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

# ===== sys.path 引导：支持 `python backend/scripts/eval.py`（项目根）与
#      `python -m scripts.eval`（backend/）两种调用，确保 `app` 可导入 =====
_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# 项目根（eval/dataset、eval/baseline.json、eval/report_*.json 在此）
_ROOT = _BACKEND.parent

from app.agent.executor import LogEventSink, run_task  # noqa: E402
from app.agent.qc import check_citations, validate_source_urls  # noqa: E402
from app.agent.task import TaskManager  # noqa: E402
from app.agent.writer import SECTION_TEMPLATE  # noqa: E402
from app.infra.config import get_settings, reset_settings_cache  # noqa: E402
from app.infra.db import Database  # noqa: E402
from app.infra.embedding import get_embedding  # noqa: E402
from app.infra.llm import get_llm  # noqa: E402
from app.infra.logger import setup_logger  # noqa: E402

# ===== 门禁阈值（PRD §1.6 目标线）=====
GATE = {
    "citation_accuracy": 0.90,
    "hallucination_rate": 0.05,
    "coverage_count": 5,  # ≥5/6 节
    "success_rate": 0.95,
}
N_SECTIONS = len(SECTION_TEMPLATE)  # 6

_DATASET_DIR = _ROOT / "eval" / "dataset"
_BASELINE = _ROOT / "eval" / "baseline.json"
_REPORT_DIR = _ROOT / "eval"


def load_dataset(topics: list[str] | None) -> list[dict]:
    """加载 eval/dataset/{topic}.json。topics=None → 全部。"""
    if not _DATASET_DIR.exists():
        return []
    files = sorted(_DATASET_DIR.glob("*.json"))
    items = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"[eval] 跳过损坏的数据集：{f.name}")
            continue
        key = data.get("topic", f.stem)
        if topics and key.lower() not in {t.lower() for t in topics}:
            continue
        items.append(data)
    if not items:
        print(f"[eval] 未找到匹配数据集（topics={topics}），请在 {_DATASET_DIR} 放置 *.json")
    return items


async def run_one(item: dict, *, real: bool, depth: str | None = None) -> dict:
    """跑单个 topic：创建任务 → run_task（停在 REVIEW）→ 取报告 → 算指标。

    用临时 db（评测隔离，不污染真实知识库）。real=False 走 mock 全链路。
    """
    s = get_settings()
    db = Database(os.path.join(tempfile.mkdtemp(prefix="agent_eval_"), "eval.db"))
    await db.init()

    llm = get_llm(s)
    embedding = get_embedding(s)

    tm = TaskManager(db)
    topic = item["topic"]
    d = depth or item.get("depth", "standard")
    t = await tm.create(
        topic,
        entity=None,
        category=None,
        depth=d,
        budget=s.MAX_SEARCH_BUDGET,
        max_steps=s.MAX_STEPS,
    )

    # 静默 sink（评测不打印事件流，避免噪音；可加 --verbose 切 PrintEventSink）
    sink = LogEventSink()
    start = time.time()
    run_err = None
    try:
        await run_task(t.id, sink, db=db, llm=llm, embedding=embedding, search=None)
    except Exception as e:  # noqa: BLE001 - run_task 已 tm.fail，此处记录不中断
        run_err = f"{type(e).__name__}: {e}"
    duration = time.time() - start

    final = await tm.get(t.id)
    report = await db.get_report(t.id)
    sources = await db.get_sources(t.id)
    sections = report.sections if report else []
    source_urls = [src.url for src in sources]

    # ----- 指标计算 -----
    # 1) 6 步覆盖完整率：每节有引用 + 非「数据不足」
    covered = 0
    for sec in sections:
        if not isinstance(sec, dict):
            continue
        content = sec.get("content", "") or ""
        cites = sec.get("citations", []) or []
        if content.startswith("数据不足") or not cites:
            continue
        covered += 1

    # 2) 引用准确率：citation URL ∈ sources 表
    all_cites: list[str] = []
    for sec in sections:
        if isinstance(sec, dict):
            all_cites.extend(sec.get("citations", []) or [])
    invalid = validate_source_urls(all_cites, source_urls)
    valid_cites = len(all_cites) - len(invalid)
    citation_accuracy = valid_cites / len(all_cites) if all_cites else 0.0

    # 3) 幻觉率：qc.check_citations（real 时用 LLM 抽断言；mock 时整节 1 断言）
    qc = await check_citations(
        sections, db, llm=(llm if real else None), task_id=t.id
    )
    hallucination_rate = qc.hallucination_rate

    # 4) 端到端成功率
    status = final.status if final else "FAILED"
    success = status in ("REVIEW", "DONE", "CONFIRMED")

    await db.close()

    return {
        "topic": topic,
        "status": status,
        "success": success,
        "coverage_count": covered,
        "coverage_total": N_SECTIONS,
        "citation_accuracy": round(citation_accuracy, 4),
        "citation_total": len(all_cites),
        "citation_invalid": len(invalid),
        "hallucination_rate": round(hallucination_rate, 4),
        "total_assertions": qc.total_assertions,
        "no_source_assertions": qc.no_source_assertions,
        "duration_sec": round(duration, 2),
        "source_count": len(source_urls),
        "run_error": run_err,
    }


def gate_check(agg: dict) -> tuple[str, list[str]]:
    """聚合指标门禁判定。返回 (PASS|FAIL, issues)。"""
    issues: list[str] = []
    if agg["citation_accuracy"] < GATE["citation_accuracy"]:
        issues.append(
            f"引用准确率 {agg['citation_accuracy']:.1%} < {GATE['citation_accuracy']:.0%}"
        )
    if agg["hallucination_rate"] > GATE["hallucination_rate"]:
        issues.append(
            f"幻觉率 {agg['hallucination_rate']:.1%} > {GATE['hallucination_rate']:.0%}"
        )
    if agg["coverage_count"] < GATE["coverage_count"]:
        issues.append(
            f"6 步覆盖 {agg['coverage_count']}/{N_SECTIONS} < {GATE['coverage_count']}"
        )
    if agg["success_rate"] < GATE["success_rate"]:
        issues.append(
            f"成功率 {agg['success_rate']:.1%} < {GATE['success_rate']:.0%}"
        )
    return ("PASS" if not issues else "FAIL"), issues


def aggregate(results: list[dict]) -> dict:
    """聚合多 topic 指标（引用准确率/幻觉率按断言池化；覆盖/耗时取均值）。"""
    n = len(results) or 1
    total_cites = sum(r["citation_total"] for r in results)
    valid_cites = sum(r["citation_total"] - r["citation_invalid"] for r in results)
    total_assert = sum(r["total_assertions"] for r in results)
    no_source = sum(r["no_source_assertions"] for r in results)
    success_n = sum(1 for r in results if r["success"])
    return {
        "citation_accuracy": round(valid_cites / total_cites, 4) if total_cites else 0.0,
        "hallucination_rate": round(no_source / total_assert, 4) if total_assert else 0.0,
        "coverage_count": round(sum(r["coverage_count"] for r in results) / n, 2),
        "success_rate": round(success_n / n, 4),
        "duration_sec": round(sum(r["duration_sec"] for r in results) / n, 2),
        "topics": n,
        "successes": success_n,
    }


def compare_baseline(agg: dict, baseline: dict) -> list[dict]:
    """与基线对比：任何指标劣化 → RED。返回每项对比。"""
    bm = baseline.get("metrics", {})
    rows: list[dict] = []
    checks = [
        ("citation_accuracy", "higher_better"),
        ("hallucination_rate", "lower_better"),
        ("coverage_count", "higher_better"),
        ("success_rate", "higher_better"),
    ]
    for key, direction in checks:
        cur = agg.get(key, 0)
        base = bm.get(key)
        if base is None:
            rows.append({"metric": key, "current": cur, "baseline": None, "verdict": "SKIP"})
            continue
        if direction == "higher_better":
            verdict = "GREEN" if cur >= base else "RED"
        else:
            verdict = "GREEN" if cur <= base else "RED"
        rows.append(
            {"metric": key, "current": cur, "baseline": base, "verdict": verdict}
        )
    return rows


def print_report(
    results: list[dict],
    agg: dict,
    gate: str,
    issues: list[str],
    baseline_rows: list[dict] | None,
) -> None:
    """控制台输出（纯文本对齐表，便于复制）。"""
    print()
    print("=" * 92)
    print("竞品研究 Agent · 评测报告")
    print("=" * 92)
    # 逐 topic
    hdr = (
        f"{'topic':<12} {'status':<10} {'cov':<6} "
        f"{'cite_acc':<10} {'hallu':<8} {'dur(s)':<8} {'srcs':<6}"
    )
    print(hdr)
    print("-" * 92)
    for r in results:
        print(
            f"{r['topic']:<12} {r['status']:<10} "
            f"{r['coverage_count']}/{r['coverage_total']:<4} "
            f"{r['citation_accuracy']:<10.1%} {r['hallucination_rate']:<8.1%} "
            f"{r['duration_sec']:<8} {r['source_count']:<6}"
        )
        if r["run_error"]:
            print(f"  └ run_error: {r['run_error']}")
    print("-" * 92)
    # 聚合
    print(
        f"{'AGG':<12} {'-':<10} {agg['coverage_count']:<6.1f} "
        f"{agg['citation_accuracy']:<10.1%} {agg['hallucination_rate']:<8.1%} "
        f"{agg['duration_sec']:<8} {'-':<6}"
    )
    print(f"  成功率: {agg['success_rate']:.1%}（{agg['successes']}/{agg['topics']}）")
    print()
    print(f"门禁（目标线）: citation≥{GATE['citation_accuracy']:.0%} | "
          f"hallucination≤{GATE['hallucination_rate']:.0%} | "
          f"coverage≥{GATE['coverage_count']}/{N_SECTIONS} | "
          f"success≥{GATE['success_rate']:.0%}")
    print(f"门禁结果: {gate}")
    if issues:
        for x in issues:
            print(f"  ✗ {x}")
    else:
        print("  ✓ 全部达标")

    if baseline_rows:
        print()
        print("-" * 92)
        print("基线对比（回归）:")
        for row in baseline_rows:
            cur = row["current"]
            base = row["baseline"]
            cur_s = f"{cur:.1%}" if isinstance(cur, float) and cur <= 1.0 else str(cur)
            base_s = f"{base:.1%}" if isinstance(base, float) and base <= 1.0 else str(base)
            print(
                f"  {row['metric']:<22} current={cur_s:<10} "
                f"baseline={base_s:<10} [{row['verdict']}]"
            )
    print("=" * 92)


async def main() -> int:
    parser = argparse.ArgumentParser(description="竞品研究 Agent 评测脚本")
    parser.add_argument("--topics", default=None, help="逗号分隔的 topic（如 coze,trae），默认全部")
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--mock", action="store_true", help="mock 模式（不触网/无 Key，CI 可用）")
    g.add_argument("--real", action="store_true", help="真实评测（需配置 DeepSeek Key）")
    parser.add_argument("--baseline", action="store_true", help="与 eval/baseline.json 对比回归")
    parser.add_argument(
        "--depth",
        default=None,
        choices=["light", "standard", "deep"],
        help="研究深度覆盖",
    )
    args = parser.parse_args()

    # 模式设定
    if args.mock:
        os.environ["MOCK_MODE"] = "true"
    elif args.real:
        os.environ["MOCK_MODE"] = "false"
    reset_settings_cache()
    s = get_settings()
    setup_logger("WARNING", s.LOG_DIR)  # 评测期降噪

    real = args.real and not s.is_mock()
    if args.real and s.is_mock():
        print("[eval] 警告：--real 但未配置 DeepSeek Key，将回退 mock（无法出真实指标）")
        real = False

    topics = [t.strip() for t in args.topics.split(",")] if args.topics else None
    dataset = load_dataset(topics)
    if not dataset:
        return 1

    print(f"[eval] 模式={'real' if real else 'mock'} topics={[d['topic'] for d in dataset]}")
    results: list[dict] = []
    for item in dataset:
        print(f"[eval] 跑 {item['topic']} ...", flush=True)
        r = await run_one(item, real=real, depth=args.depth)
        results.append(r)

    agg = aggregate(results)
    gate, issues = gate_check(agg)

    baseline_rows = None
    if args.baseline and _BASELINE.exists():
        baseline = json.loads(_BASELINE.read_text(encoding="utf-8"))
        baseline_rows = compare_baseline(agg, baseline)

    print_report(results, agg, gate, issues, baseline_rows)

    # 写 JSON 报告
    _REPORT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    report_path = _REPORT_DIR / f"report_{ts}.json"
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "real" if real else "mock",
        "gate": gate,
        "gate_thresholds": GATE,
        "issues": issues,
        "aggregate": agg,
        "per_topic": results,
        "baseline_compare": baseline_rows,
    }
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[eval] 报告已写入：{report_path}")

    return 0 if gate == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
