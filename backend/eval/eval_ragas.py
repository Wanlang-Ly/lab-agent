"""RAGAS 忠实度 / 上下文召回评测。

先运行 eval_qa.py 生成 results/qa.json，再在独立的评测环境里运行本脚本：
    pip install -r eval/requirements-eval.txt
    python eval/eval_ragas.py --threshold 0.5

本脚本只依赖 ragas / datasets / langchain-openai，不导入后端 app，
避免评测依赖影响主程序环境。
"""
import argparse
import json
import os
import sys
from pathlib import Path

# Python 3.14 + nest_asyncio 1.6 会让 asyncio.wait_for(timeout=None) 报
# "Timeout should be used inside a task"。RAGAS 0.2.x 在 import 时会调用
# nest_asyncio.apply()，这里在 import ragas 之前把它变成 no-op。
try:
    import nest_asyncio

    nest_asyncio.apply = lambda *args, **kwargs: None
except ImportError:
    pass

BACKEND_DIR = Path(__file__).resolve().parents[1]
RESULTS_DIR = Path(__file__).with_name("results")


def load_env_file(path: Path) -> None:
    """从 backend/.env 读取配置；只设置环境变量，不打印内容。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_records(qa_file: Path, threshold: float, scope: str) -> list:
    if not qa_file.exists():
        raise SystemExit(
            f"找不到 {qa_file}。请先运行：python eval/eval_qa.py --split accept --thresholds 0,0.5"
        )
    records = json.loads(qa_file.read_text(encoding="utf-8"))
    rows = [
        row
        for row in records
        if row.get("threshold") == threshold
        and row.get("split") == "accept"
        and row.get("answer")
    ]
    if scope == "in_domain":
        # 无命中题按设计没有上下文，RAGAS 的 faithfulness/context_recall 不适用，
        # 单独用拒答准确率评估。
        rows = [row for row in rows if not row.get("expect_no_hit")]
    if not rows:
        raise SystemExit(f"qa.json 里没有 threshold={threshold} 的验收记录")
    return rows


def load_no_hit_records(qa_file: Path, threshold: float) -> list:
    if not qa_file.exists():
        return []
    records = json.loads(qa_file.read_text(encoding="utf-8"))
    return [
        row
        for row in records
        if row.get("threshold") == threshold
        and row.get("split") == "accept"
        and row.get("expect_no_hit")
    ]


def build_judge():
    try:
        from langchain_openai import ChatOpenAI
        from ragas.llms import LangchainLLMWrapper
    except ImportError as exc:
        raise SystemExit(
            "缺少评测依赖。请先安装：pip install -r eval/requirements-eval.txt"
        ) from exc

    api_key = os.getenv("LLM_API_KEY")
    base_url = os.getenv("LLM_BASE_URL")
    model = os.getenv("LLM_MODEL")
    if not all([api_key, base_url, model]):
        raise SystemExit("缺少 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL，请检查 backend/.env")

    llm = ChatOpenAI(
        api_key=api_key,
        base_url=base_url,
        model=model,
        temperature=0,
    )
    return LangchainLLMWrapper(llm)


def run_new_api(rows: list, judge):
    from ragas import EvaluationDataset, SingleTurnSample, evaluate
    from ragas.metrics import Faithfulness, LLMContextRecall
    from ragas.run_config import RunConfig

    samples = []
    for row in rows:
        samples.append(
            SingleTurnSample(
                user_input=row["question"],
                response=row["answer"],
                retrieved_contexts=[ctx["content"] for ctx in row.get("contexts", [])],
                reference=row["reference"],
            )
        )
    dataset = EvaluationDataset(samples=samples)
    # RPM 很低时串行执行，避免 16 个并发一起撞 429
    run_config = RunConfig(max_workers=1, max_retries=6, max_wait=60, timeout=180)
    return evaluate(
        dataset,
        metrics=[Faithfulness(), LLMContextRecall()],
        llm=judge,
        run_config=run_config,
    )


def run_old_api(rows: list, judge):
    from datasets import Dataset
    from ragas import evaluate
    from ragas.metrics import context_recall, faithfulness
    from ragas.run_config import RunConfig

    dataset = Dataset.from_dict(
        {
            "question": [row["question"] for row in rows],
            "answer": [row["answer"] for row in rows],
            "contexts": [
                [ctx["content"] for ctx in row.get("contexts", [])] for row in rows
            ],
            "ground_truth": [row["reference"] for row in rows],
        }
    )
    run_config = RunConfig(max_workers=1, max_retries=6, max_wait=60, timeout=180)
    return evaluate(
        dataset,
        metrics=[faithfulness, context_recall],
        llm=judge,
        run_config=run_config,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--qa-file", type=Path, default=RESULTS_DIR / "qa.json")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--scope",
        choices=["in_domain", "all"],
        default="in_domain",
        help="in_domain=只算有上下文的可回答题；all=包含无命中题（不推荐）",
    )
    args = parser.parse_args()

    load_env_file(BACKEND_DIR / ".env")
    rows = load_records(args.qa_file, args.threshold, args.scope)
    no_hit_rows = load_no_hit_records(args.qa_file, args.threshold)
    if args.limit:
        rows = rows[: args.limit]

    judge = build_judge()
    try:
        from ragas import EvaluationDataset  # noqa: F401

        result = run_new_api(rows, judge)
        api = "ragas>=0.2"
    except ImportError:
        result = run_old_api(rows, judge)
        api = "ragas<0.2"

    print(f"使用 {api}，样本数 {len(rows)}")
    try:
        dataframe = result.to_pandas()
    except Exception as exc:
        print(f"无法转换为 DataFrame：{exc}")
        print(result)
        return

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = RESULTS_DIR / f"ragas_{args.threshold:.2f}_{args.scope}.csv"
    dataframe.to_csv(csv_path, index=False, encoding="utf-8-sig")

    no_hit_correct = sum(1 for row in no_hit_rows if row.get("correct"))
    summary = {
        "threshold": args.threshold,
        "scope": args.scope,
        "samples": len(dataframe),
        "metrics": {},
        "no_hit_refusal": f"{no_hit_correct}/{len(no_hit_rows)}",
    }
    for metric in ("faithfulness", "context_recall"):
        if metric in dataframe.columns:
            summary["metrics"][metric] = round(float(dataframe[metric].mean()), 4)
    summary_path = RESULTS_DIR / f"ragas_{args.threshold:.2f}_{args.scope}.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"已写入 {csv_path}")
    print(f"已写入 {summary_path}")


if __name__ == "__main__":
    main()
