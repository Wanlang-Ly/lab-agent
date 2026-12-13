# 评测说明

评测分三层，另有两组不依赖大模型的回归测试；它们互不影响主程序：

1. **检索评测**：只测“应该命中的文档有没有被检索到”，不调用大模型，结果确定。
2. **问答准确率**：检索 -> 生成回答 -> 大模型裁判判对错，对应简历里的“20 条抽测准确率”。
3. **RAGAS 评测**：忠实度（faithfulness）和上下文召回（context_recall），在独立环境运行。

## 评测集

`questions.jsonl` 共 30 条：

- `split=tune`：10 条，用来选相似度阈值，不参与最终验收。
- `split=accept`：20 条，其中 15 条知识库内问题，5 条知识库外问题（期望拒答）。
- 最终简历数字用 `accept` 的 20 条，避免“用调参的题验收”。

## 1. 检索评测（不需要大模型）

先激活你平时启动后端的 Python 环境（本机验证用的是项目根目录 `.venv`），然后在 `backend` 目录下运行：

```bash
# 扫描阈值，用 tune 集选一个合适的阈值
python eval\eval_retrieval.py --tune

# 用选定的阈值跑 20 条验收题
python eval\eval_retrieval.py --split accept --threshold 0.5

# 复现旧版口径，用于前后对比：1/(1+dist) 打分 + 关闭字面重合度兜底
python eval\eval_retrieval.py --split accept --threshold 0.5 --legacy
```

`--legacy` 只用于评测，生产默认仍是余弦口径 + 字面兜底。输出文件会带 `_legacy` 后缀。

输出：

- `results/threshold_tuning.md`
- `results/retrieval_0.50_accept.md`

指标：

- `hit@1`：第一条结果就是期望文档，简历里的“检索准确率”用这个口径。
- `hit@k`：前 k 条里出现期望文档。
- `recall`：期望文档被召回的比例。

## 2. 问答准确率（需要 LLM 接口）

先跑 2 条冒烟测试：

```bash
python eval\eval_qa.py --limit 2
```

再跑完整的 20 条验收题，同时对比“阈值关 / 阈值开”：

```bash
python eval\eval_qa.py --split accept --thresholds 0,0.5
```

如果接口返回 429（请求频率限制），脚本会自动退避重试；RPM 很低时建议先完成服务商的实名认证，或者先用 `--limit` 跑小样本。中途断了可以加 `--resume` 续跑。

如果只想先拿到准确率，可以用规则裁判（检查关键数字/关键词，不调用裁判模型）：

```bash
python eval\eval_qa.py --split accept --thresholds 0,0.5 --judge rule
```

规则裁判的结果记作“规则口径准确率”；RAGAS 忠实度/上下文召回仍然需要 LLM 裁判，不能用规则裁判替代。

输出：

- `results/qa.json`：每题的回答、检索上下文、裁判结果。
- `results/qa.md`：按阈值汇总的准确率。

注意：这一步会调用大模型。验收集 20 条 × 2 个阈值 ×（回答 + 裁判）大约 80 次调用；如果跑全部 30 条大约 120 次。按你的接口价格会产生少量费用。

## 3. RAGAS 忠实度 / 上下文召回（独立环境）

RAGAS 对 LangChain 版本比较敏感，建议单独建环境，避免影响主程序：

```bash
cd backend
python -m venv .venv-eval
.venv-eval\Scripts\activate
pip install -r eval\requirements-eval.txt
python eval\eval_ragas.py --threshold 0.5
```

先确保已经跑过 `eval_qa.py` 并生成 `results/qa.json`。脚本只读取 QA 结果，不导入后端 `app`，所以不需要主程序环境。

默认只算 **15 条可回答题**（有检索上下文）；5 条无命中题按设计没有上下文，RAGAS 的 faithfulness/context_recall 不适用，单独用 `no_hit_refusal` 统计拒答准确率。

输出：

- `results/ragas_0.50_in_domain.csv`：逐题分数。
- `results/ragas_0.50_in_domain.json`：忠实度、上下文召回均值，以及 `no_hit_refusal`。

如果确实想看包含 no-hit 的“全量”口径，加 `--scope all`；但 no-hit 会被 RAGAS 记 0 分，不代表回答错误。

如果安装 `ragas` 时和主程序依赖冲突，不要装进 `backend/.venv`；保持 `.venv-eval` 独立即可。

## 4. 工具边界测试（不需要大模型）

```bash
python eval\test_tool_boundary.py
```

验证：

- 只读子 Agent 的工具清单里没有 `create_lab_reservation`。
- 未获得写权限时，创建预约工具直接拒绝。
- 重复检索片段复用同一个引用编号。

## 5. 预约回归测试（不需要大模型）

```bash
python eval\test_reservation_ownership.py
python eval\test_reservation_lock.py
```

验证：

- 预约设备时，设备必须属于所选实验室；错配会被拒绝。
- 创建预约前会锁住目标实验室行；校验或插入失败会回滚释放锁。

## 文件说明

| 文件 | 作用 |
| :--- | :--- |
| `questions.jsonl` | 30 条评测题（10 调参 + 20 验收） |
| `eval_retrieval.py` | 检索命中率 / 召回率，不需要大模型 |
| `eval_qa.py` | 问答准确率，需要 LLM 接口 |
| `eval_ragas.py` | RAGAS 忠实度 / 上下文召回，独立环境 |
| `test_tool_boundary.py` | 读写工具边界与引用编号测试 |
| `test_reservation_ownership.py` | 设备归属校验回归 |
| `test_reservation_lock.py` | 并发锁与回滚回归 |
| `requirements-eval.txt` | RAGAS 评测环境依赖 |
| `results/` | 评测输出（Markdown / JSON / CSV） |
