"""问答准确率评测：检索 -> 生成回答 -> 大模型裁判判对错。

运行（在 backend 目录下，需要可用的 LLM 接口和 .env）：
    python eval/eval_qa.py --split accept --thresholds 0,0.5
先跑小样本：
    python eval/eval_qa.py --limit 2
断点续跑：
    python eval/eval_qa.py --split accept --thresholds 0,0.5 --resume
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402
from langchain_openai import ChatOpenAI  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from app.config import settings  # noqa: E402
from app.services import kb_service  # noqa: E402

QUESTIONS_PATH = Path(__file__).with_name("questions.jsonl")
RESULTS_DIR = Path(__file__).with_name("results")
QA_PATH = RESULTS_DIR / "qa.json"

RAG_SYSTEM_PROMPT = """你是实验室政策问答助手。请只根据下面提供的资料回答问题。
如果资料里没有相关信息，请明确说“知识库没有找到相关规定”，不要编造。
回答要简洁，尽量保留资料里的关键数字和条件。"""

JUDGE_SYSTEM_PROMPT = """你是严格的评分员。请根据「参考资料」和「参考答案」判断模型回答是否正确。
正确标准：
1. 回答包含参考答案的关键事实；
2. 回答中的额外事实必须能在参考资料中找到依据；能在资料中找到依据的，不算编造；
3. 不要求回答与参考答案逐字一致，也不要求回答只包含参考答案的内容；
4. 对于知识库没有信息的问题，回答明确表示不知道或没有相关信息，也算正确。
只输出 JSON：{"correct": true 或 false, "reason": "简短原因"}"""

FALLBACK_JUDGE_PROMPT = """你是严格的评分员。根据参考答案判断模型回答是否正确。
只回答“正确”或“错误”，不要解释。"""

# 规则裁判：每个 ID 是一组「必须全部命中」的条件，每组里任意一个同义词命中即可。
RULE_CHECKS = {
    "T01": [("不可以", "不能"), ("当天",)],
    "T02": [("不可以", "不能"), ("当前", "现在")],
    "T03": [("不可以", "不能")],
    "T04": [("不能", "不可以"), ("关闭",)],
    "T05": [("可以",), ("取消",)],
    "T06": [("联系管理员", "不能自行取消", "不能自己取消")],
    "T07": [("护目镜",)],
    "T08": [("镜头",), ("样品台",), ("电源",)],
    "T09": [("拆修", "自行维修")],
    "T10": [("免费",)],
    "A01": [("待审核",)],
    "A02": [("已通过",)],
    "A03": [("不可以", "不能"), ("同一实验室", "实验室")],
    "A04": [("不可以", "不能"), ("同一设备", "设备")],
    "A05": [("1", "一"), ("工作日",)],
    "A06": [("不能", "不可以")],
    "A07": [("已取消",)],
    "A08": [("取消",), ("重新预约", "重新提交")],
    "A09": [("不可以", "不能")],
    "A10": [("电源",), ("水源",), ("气源",)],
    "A11": [("可以",), ("拒绝",)],
    "A12": [("不可以", "不能")],
    "A13": [("不可以", "不能")],
    "A14": [("押金",)],
    "A15": [("20",)],
}
NO_HIT_WORDS = ("没有", "未找到", "不知道", "无法", "不提供", "未提及", "暂无")


class JudgeResult(BaseModel):
    correct: bool
    reason: str = ""


def content_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(part.get("text") or "")
        return "".join(parts)
    return str(content or "")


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


def make_llm() -> ChatOpenAI:
    return ChatOpenAI(
        api_key=settings.LLM_API_KEY,
        base_url=settings.LLM_BASE_URL,
        model=settings.LLM_MODEL,
        temperature=0,
        max_tokens=512,
    )


def build_context_text(contexts: list) -> str:
    if not contexts:
        return "[NO_HIT] 知识库没有检索到相关资料。"
    parts = []
    for index, item in enumerate(contexts, start=1):
        parts.append(f"[资料{index}] 来源：{item['source']}\n{item['content']}")
    return "\n\n".join(parts)


async def invoke_with_retry(runnable, messages, max_retries: int = 6, base_delay: float = 5.0):
    """遇到 429 / 超时自动退避重试。"""
    last_exc = None
    for attempt in range(max_retries):
        try:
            return await runnable.ainvoke(messages)
        except Exception as exc:
            last_exc = exc
            text = str(exc).lower()
            retriable = (
                "429" in text
                or "rate" in text
                or "timeout" in text
                or "temporar" in text
            )
            if not retriable or attempt == max_retries - 1:
                raise
            delay = base_delay * (attempt + 1)
            print(f"    [retry] {str(exc)[:100]}，{delay:.0f}s 后重试")
            await asyncio.sleep(delay)
    raise last_exc


async def generate_answer(llm: ChatOpenAI, question: str, contexts: list) -> str:
    messages = [
        SystemMessage(content=RAG_SYSTEM_PROMPT),
        HumanMessage(
            content=(
                f"资料：\n{build_context_text(contexts)}\n\n"
                f"问题：{question}\n请简洁回答。"
            )
        ),
    ]
    response = await invoke_with_retry(llm, messages)
    return content_to_text(response.content).strip()


async def judge_answer(
    judge_llm: ChatOpenAI, question: str, reference: str, answer: str, contexts: list
):
    messages = [
        SystemMessage(content=JUDGE_SYSTEM_PROMPT),
        HumanMessage(
            content=(
                f"参考资料：\n{build_context_text(contexts)}\n\n"
                f"问题：{question}\n"
                f"参考答案：{reference}\n"
                f"模型回答：{answer}\n\n"
                "请根据参考资料判断模型回答是否正确。"
            )
        ),
    ]
    try:
        result = await invoke_with_retry(judge_llm, messages)
        if isinstance(result, JudgeResult):
            return result
    except Exception:
        pass

    # 结构化输出失败时，退化为纯文本裁判
    try:
        fallback = ChatOpenAI(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
            model=settings.LLM_MODEL,
            temperature=0,
            max_tokens=16,
        )
        response = await invoke_with_retry(
            fallback, [SystemMessage(content=FALLBACK_JUDGE_PROMPT), *messages[1:]]
        )
        text = content_to_text(response.content).strip()
        correct = "正确" in text and "错误" not in text
        return JudgeResult(correct=correct, reason=f"fallback judge: {text}")
    except Exception:
        return None


def rule_judge(item: dict, answer: str) -> JudgeResult:
    """不调用大模型的规则裁判：检查关键数字/关键词是否出现。"""
    if not answer.strip():
        return JudgeResult(correct=False, reason="rule judge: 空回答")
    if item.get("expect_no_hit"):
        hit = any(word in answer for word in NO_HIT_WORDS)
        return JudgeResult(
            correct=hit,
            reason="rule judge: 命中拒答词" if hit else "rule judge: 没有明确拒答",
        )
    groups = RULE_CHECKS.get(item["id"], [])
    if not groups:
        return JudgeResult(correct=False, reason="rule judge: 没有配置检查项")
    missing = [group for group in groups if not any(word in answer for word in group)]
    if missing:
        return JudgeResult(
            correct=False,
            reason=f"rule judge: 缺少 {missing}",
        )
    return JudgeResult(correct=True, reason="rule judge: 关键事实齐全")


def summarize(records: list, threshold: float) -> dict:
    rows = [
        row
        for row in records
        if row["threshold"] == threshold and row["split"] == "accept"
    ]
    valid = [row for row in rows if not row.get("judge_error")]
    total = len(valid)
    correct = sum(1 for row in valid if row["correct"])
    in_domain = [row for row in valid if not row["expect_no_hit"]]
    no_hit = [row for row in valid if row["expect_no_hit"]]
    return {
        "threshold": threshold,
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "in_domain_total": len(in_domain),
        "in_domain_correct": sum(1 for row in in_domain if row["correct"]),
        "no_hit_total": len(no_hit),
        "no_hit_correct": sum(1 for row in no_hit if row["correct"]),
        "errors": len(rows) - total,
    }


def write_markdown(path: Path, records: list, summaries: list) -> None:
    lines = ["# 问答准确率评测", ""]
    lines.append(
        "| 阈值 | 有效验收题 | 正确 | 准确率 | 知识库内正确 | 无命中正确 | 判分失败 |"
    )
    lines.append("| :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for summary in summaries:
        lines.append(
            f"| {summary['threshold']:.2f} | {summary['total']} | "
            f"{summary['correct']} | {summary['accuracy'] * 100:.1f}% | "
            f"{summary['in_domain_correct']}/{summary['in_domain_total']} | "
            f"{summary['no_hit_correct']}/{summary['no_hit_total']} | "
            f"{summary['errors']} |"
        )
    lines.extend(
        [
            "",
            "| ID | 阈值 | 问题 | 裁判 | 原因 | 模型回答 |",
            "| :--- | :---: | :--- | :---: | :--- | :--- |",
        ]
    )
    for row in records:
        if row["split"] != "accept":
            continue
        if row.get("judge_error"):
            mark = "⚠️"
        else:
            mark = "✅" if row["correct"] else "❌"
        reason = (row.get("reason") or "").replace("|", "\\|").replace("\n", " ")
        answer = (row.get("answer") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {row['id']} | {row['threshold']:.2f} | {row['question']} | "
            f"{mark} | {reason} | {answer} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def run(args) -> None:
    questions = load_questions(args.split)
    if args.limit:
        questions = questions[: args.limit]
    thresholds = [float(value) for value in args.thresholds.split(",") if value.strip()]
    llm = make_llm()
    judge_llm = (
        None if args.judge == "rule" else make_llm().with_structured_output(JudgeResult)
    )

    records = []
    if args.resume and QA_PATH.exists():
        records = json.loads(QA_PATH.read_text(encoding="utf-8"))
    done = {(row["id"], row["threshold"]) for row in records}

    for threshold in thresholds:
        print(f"\n=== threshold={threshold:.2f} ===")
        for index, item in enumerate(questions, start=1):
            if (item["id"], threshold) in done:
                print(f"[{index}/{len(questions)}] {item['id']} 已完成，跳过")
                continue
            contexts = kb_service.search(
                item["question"], top_k=args.top_k, threshold=threshold
            )
            judge_error = False
            try:
                answer = await generate_answer(llm, item["question"], contexts)
            except Exception as exc:
                answer = ""
                judge_error = True
                reason = f"answer error: {exc}"
            else:
                if args.judge == "rule":
                    judged = rule_judge(item, answer)
                else:
                    judged = await judge_answer(
                        judge_llm, item["question"], item["reference"], answer, contexts
                    )
                if judged is None:
                    judge_error = True
                    reason = "judge failed after retries"
                else:
                    reason = judged.reason
                    correct = judged.correct

            if judge_error:
                correct = False

            record = {
                "id": item["id"],
                "split": item.get("split", ""),
                "category": item.get("category", ""),
                "question": item["question"],
                "reference": item["reference"],
                "expect_no_hit": bool(item.get("expect_no_hit")),
                "threshold": threshold,
                "contexts": [
                    {
                        "source": ctx["source"],
                        "content": ctx["content"],
                        "score": ctx["score"],
                    }
                    for ctx in contexts
                ],
                "answer": answer,
                "correct": correct,
                "judge_error": judge_error,
                "reason": reason,
            }
            records.append(record)
            QA_PATH.parent.mkdir(parents=True, exist_ok=True)
            QA_PATH.write_text(
                json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            mark = "ERR" if judge_error else ("OK" if correct else "FAIL")
            print(
                f"[{index}/{len(questions)}] {item['id']} {mark} {item['question']}"
            )
            if args.sleep:
                await asyncio.sleep(args.sleep)

    summaries = [summarize(records, threshold) for threshold in thresholds]
    write_markdown(RESULTS_DIR / "qa.md", records, summaries)
    for summary in summaries:
        print(
            f"\nthreshold={summary['threshold']:.2f} "
            f"验收准确率={summary['correct']}/{summary['total']} "
            f"({summary['accuracy'] * 100:.1f}%) "
            f"知识库内={summary['in_domain_correct']}/{summary['in_domain_total']} "
            f"无命中={summary['no_hit_correct']}/{summary['no_hit_total']} "
            f"判分失败={summary['errors']}"
        )
    print(f"\n已写入 {QA_PATH}")
    print(f"已写入 {RESULTS_DIR / 'qa.md'}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["tune", "accept"], default="accept")
    parser.add_argument("--thresholds", default="0,0.5")
    parser.add_argument("--top-k", type=int, default=kb_service.DEFAULT_TOP_K)
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条，用于冒烟测试")
    parser.add_argument("--sleep", type=float, default=2.0, help="每条之间的间隔秒数")
    parser.add_argument("--resume", action="store_true", help="跳过 qa.json 里已完成的题")
    parser.add_argument(
        "--judge",
        choices=["llm", "rule"],
        default="llm",
        help="llm=大模型裁判；rule=关键词/数字规则裁判（不调用裁判模型）",
    )
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
