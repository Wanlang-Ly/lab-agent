"""检索评测：只测「应该命中的文档有没有被检索到」，不调用大模型。

运行（在 backend 目录下）：
    python eval/eval_retrieval.py --split accept --threshold 0.5
    python eval/eval_retrieval.py --tune
"""
import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import kb_service  # noqa: E402

QUESTIONS_PATH = Path(__file__).with_name("questions.jsonl")
RESULTS_DIR = Path(__file__).with_name("results")


def load_questions(split: str | None = None) -> list:
    questions = []
    with QUESTIONS_PATH.open(encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if split and item.get("split") != split:
                continue
            questions.append(item)
    return questions


def evaluate(questions: list, threshold: float, top_k: int, legacy: bool = False) -> list:
    rows = []
    for item in questions:
        results = kb_service.search(
            item["question"],
            top_k=top_k,
            threshold=threshold,
            use_lexical_guard=not legacy,
            score_mode="legacy" if legacy else "cosine",
        )
        sources = [result["source"] for result in results]
        expected = item.get("expected_sources") or []

        if item.get("expect_no_hit"):
            no_hit = len(results) == 0
            hit1 = hitk = no_hit
            recall = 1.0 if no_hit else 0.0
        else:
            hit1 = bool(sources) and sources[0] in expected
            hitk = any(source in expected for source in sources)
            recall = len(set(sources) & set(expected)) / len(expected) if expected else 0.0

        rows.append(
            {
                "id": item["id"],
                "category": item.get("category", ""),
                "question": item["question"],
                "expected": expected,
                "got": sources,
                "hit1": hit1,
                "hitk": hitk,
                "recall": recall,
                "top_score": results[0]["score"] if results else None,
                "expect_no_hit": bool(item.get("expect_no_hit")),
            }
        )
    return rows


def summarize(rows: list) -> dict:
    total = len(rows)
    if total == 0:
        return {"total": 0, "hit@1": 0.0, "hit@k": 0.0, "recall": 0.0}
    return {
        "total": total,
        "hit@1": round(sum(row["hit1"] for row in rows) / total, 4),
        "hit@k": round(sum(row["hitk"] for row in rows) / total, 4),
        "recall": round(sum(row["recall"] for row in rows) / total, 4),
    }


def write_markdown(path: Path, threshold: float, top_k: int, rows: list, summary: dict) -> None:
    lines = [
        f"# 检索评测（threshold={threshold:.2f}, top_k={top_k}）",
        "",
        f"- 题目数：{summary['total']}",
        f"- 准确率 hit@1：{summary['hit@1'] * 100:.1f}%",
        f"- 命中率 hit@k：{summary['hit@k'] * 100:.1f}%",
        f"- 召回率 recall：{summary['recall'] * 100:.1f}%",
        "",
        "| ID | 问题 | 期望来源 | 实际来源 | hit@1 | hit@k | 最高分 |",
        "| :--- | :--- | :--- | :--- | :---: | :---: | :---: |",
    ]
    for row in rows:
        got = "、".join(row["got"]) or "（无）"
        expected = "、".join(row["expected"]) or "（期望无命中）"
        score = f"{row['top_score']:.3f}" if row["top_score"] is not None else "-"
        lines.append(
            f"| {row['id']} | {row['question']} | {expected} | {got} | "
            f"{'✅' if row['hit1'] else '❌'} | {'✅' if row['hitk'] else '❌'} | {score} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_tuning(top_k: int) -> None:
    questions = load_questions("tune")
    thresholds = [0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70]
    lines = [
        "# 阈值扫描（tune 集）",
        "",
        "| 阈值 | hit@1 | hit@k | recall |",
        "| :---: | :---: | :---: | :---: |",
    ]
    for threshold in thresholds:
        rows = evaluate(questions, threshold, top_k)
        summary = summarize(rows)
        lines.append(
            f"| {threshold:.2f} | {summary['hit@1'] * 100:.1f}% | "
            f"{summary['hit@k'] * 100:.1f}% | {summary['recall'] * 100:.1f}% |"
        )
        print(
            f"threshold={threshold:.2f} hit@1={summary['hit@1']:.2%} "
            f"hit@k={summary['hit@k']:.2%} recall={summary['recall']:.2%}"
        )
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    output = RESULTS_DIR / "threshold_tuning.md"
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n已写入 {output}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--threshold", type=float, default=kb_service.DEFAULT_SCORE_THRESHOLD)
    parser.add_argument("--top-k", type=int, default=kb_service.DEFAULT_TOP_K)
    parser.add_argument("--split", choices=["tune", "accept"], default=None)
    parser.add_argument("--tune", action="store_true", help="扫描一组阈值，用 tune 集选阈值")
    parser.add_argument(
        "--legacy",
        action="store_true",
        help="旧版对比：1/(1+dist) 打分 + 关闭字面重合度兜底",
    )
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    if args.tune:
        run_tuning(args.top_k)
        return

    questions = load_questions(args.split)
    rows = evaluate(questions, args.threshold, args.top_k, legacy=args.legacy)
    summary = summarize(rows)
    for row in rows:
        mark = "OK" if row["hit1"] else "MISS"
        print(
            f"[{mark}] {row['id']} {row['question']} -> {row['got']} "
            f"(expected {row['expected']})"
        )
    print(
        f"\ntotal={summary['total']} hit@1={summary['hit@1']:.2%} "
        f"hit@k={summary['hit@k']:.2%} recall={summary['recall']:.2%}"
    )
    suffix = f"_{args.split}" if args.split else ""
    if args.legacy:
        suffix += "_legacy"
    output = RESULTS_DIR / f"retrieval_{args.threshold:.2f}{suffix}.md"
    write_markdown(output, args.threshold, args.top_k, rows, summary)
    print(f"已写入 {output}")


if __name__ == "__main__":
    main()
