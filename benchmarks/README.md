# benchmark

这里保存真实候选、人工金标与模型输出的离线评估数据。金标只用于评估，不进入运行时。

> 语音谐音与跨语种空耳的小样本回归用例已收敛为常规单元测试（TS：`tests/test-phonetic.test.ts`、`tests/test-translit.test.ts`；Python：`astrbot-meme-cli/tests/test_phonetic_and_translit.py`），不再作为独立 benchmark 维护。

## v5 策展题（`curator-v3`）——当前主基准

设计契约见 [`docs/benchmark-v5-curator.md`](../docs/benchmark-v5-curator.md)。一句话：**被测 agent 拿到候选，自己用 `meme add`/`meme ban` 建库，裁判再用隐藏查询集跑 `meme lookup` 记 TP/TN/FP/FN**。`curator-v3` 累积 2026-11-27/28/29 与 12-03/05 九轮 surf（round 26–34），规模为 211 条候选、53 个家族、166 个噪音候选、661 条隐藏查询；空库/满分库基线已验收，尚未跑模型评测，详见 [`curator-v3/README.md`](curator-v3/README.md)。

红线：主分只能来自库的行为，不能来自 agent 的文字答案；查询集只引用本版本种子候选与金标家族，不得用无关 fixture。题目变化创建新版本，不覆盖旧版；`curator-v1`（71/29/45/264）与 `curator-v2`（82/13/79/249）的数据和成绩均保留。

## 金标源：candidate-judgment

- **candidate-judgment-v6**：累积金标（round 26–34），211 条 case / 211 条 label / 53 家族 / 166 噪音候选；43 个暂缓/存疑/争议 cid 在 `excluded.json`。
- **candidate-judgment-v5**：2026-11-27 金标，82 条 case / 82 条 label / 13 家族 / 79 噪音候选。
- **candidate-judgment-v4**：v1 的 72 题金标源，保留历史溯源。

## 原则

1. 案例与金标分开存放，答题 agent 只读各自 run 目录的 prompt / 候选，不可见查询集与金标。
2. 查询集与评分逻辑全部机械可校验（`scripts/curator-queries.ts check`）；出题与复核由独立子代理完成，模型记录在对应版本 `manifest.json`。
3. 上下文或题目发生变化时创建新版本，不覆盖当前版本。
4. run 产物（`curator-*/runs/`）与逐题大报告不入 git；摘要可入库。
5. npm 发布包不含 `benchmarks/`。

## 命令

```sh
export CURATOR_BENCH_ROOT=benchmarks/curator-v3
export CURATOR_GOLD_DIR=benchmarks/candidate-judgment-v6

npx tsx scripts/curator-queries.ts check   # 查询集机械校验（默认 v1；上述环境变量切换 v3）
npx tsx scripts/curator-run.ts init|judge|verify --run-id R
npx tsx scripts/curator-score.ts --run R   # 逐题 P/R/F1 + subtask + 消融入口
npx vitest run tests/test-curator.test.ts
```
