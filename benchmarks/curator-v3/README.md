# curator-v3 —— 2026-11-27/28/29 + 12-03 surf 累积定稿

`curator-v3` 是 `curator-v2` 的独立累积版，保留 v1/v2 数据与成绩。金标源为 [`candidate-judgment-v6`](../candidate-judgment-v6/)，候选来自 2026-11-27/28/29 与 12-03 八轮 B站 surf 增量（round 26–33）。

> 当前状态：**基线已验收，未跑模型评测**。等 benchmark 基本定稿后再进行大规模测试。

## 数据

- 种子候选：180 行，无金标字段。
- 家族：38 个（v2 的 13 个 + 11-28 批 9 个 + 11-29 批 6 个 + 12-04 批 10 个）。
- 噪音候选：154 个（`candidate_verdict=not-meme`，含真家族的截断候选头；`c_90241` 已升级为家族成员，不再计入噪音）。
- 查询：532 条 = 38 家族（2–3 正 + 3–4 负）+ 154 噪音候选 ×2。
- 排除在评分外：40 个暂缓/存疑 cid，见 [`excluded.json`](../candidate-judgment-v6/excluded.json)。

## 基线（2026-12-04 重跑）

| run | P | R | F1 | family_pass | noise_pass |
|---|---:|---:|---:|---|---|
| empty | 0 | 0 | 0 | 0/38 | 154/154 |
| perfect | 1.000 | 1.000 | 1.000 | 38/38 | 154/154 |

满分库 38 个词条全部经 wrapper 真实 `add`、backtest 全过；空库/满分库同库快照重跑逐字节一致。known note：q-0065（极其极其极其正例）文本含「没绷住」，被 beng 词条额外命中——只记 extra_hits，不改判定。满分库的「口牙」词条带 `forbid_inner`，「魔了」带 `forbid_context=[入,着,走火]`，「吓哭了」带 `forbid_context=[被]`，用于兜住 6 条 `constraint-dependent` 负例。

## 2026-11-28 批新增 9 个家族

| family | canonical | 操作员裁定 |
|---|---|---|
| yu-ba-gu | 鱼八股 | 大肥鱼人格套话；通用“我认/这句话稳”不作独立 matcher |
| neng-gong-zhi-ren | 能工智人 | “人工智能”四字重排调侃 |
| nao-yu-zai | 闹鱼灾 | AI评论区/拟人鱼账号泛滥的固定比喻 |
| gu-gu-ge-ge | 谷谷歌歌 | Gemini 叠词人格昵称 |
| da-fei-yu | 大肥鱼 | DeepSeek 社区人格；只收完整“大肥鱼” |
| kong-bei-qie | 空悲切 | 操作员确认真梗 |
| chao-da-bei | 超大杯 | 表示“非常厉害”；普通容器尺寸作硬负例 |
| claude-da-xiao-jie | Claude大小姐 | “克劳德大小姐”也是别名；query 必须提供 AI/模型上下文 |
| wo-qu-zhen-x-le | 我去真\<X\>了 | 起源于“康神开播了？真的假的？我去真开播了” |

## 2026-11-29 增量（第 32 轮 surf）

- 新增 6 家族：`hao-mao`（豪猫，好猫谐音变体——只收「豪猫」，「好猫」仅 aliases 收口不进 matcher）、`xi-kang`（细糠）、`qi-xiao`（气笑）、`you-dian-dong-xi`（有点东西）、`x-jie-jin-qu`（\<X\>节金曲，原 excluded 毕业升级）、`beng`（没绷住家族以两条 sibling 证据入集：c_91053/c_72956）。
- `excluded` 毕业：豪猫（c_67331）、〈X〉节金曲（c_79204）证据补足升级收录；〈X〉我记下的候选已被低价值早清收割，留观状态未变。
- 操作员裁定：「我复活」（c_73395）不算梗，不入集；细糠/气笑/有点东西为存量惯用语确认收录。
- 出题（T9–T12，82 条）：出题与复核均由独立 subagent 完成（glm-5.3-flash，未显式传参）；复核含 19 词条真 matcher 满分模拟 82/82 通过。难题混淆点均为证据可解释的真实对照（好猫/豪猫同词面、儿童金曲无节槽、精疲力竭包含非命中等）。

## 2026-12-04 增量（第 33 轮 surf，22 新视频 / 2905 条新评论）

- 新增 10 家族（操作员逐词确认为真实梗，分两批）：`he-yi-wei`（何意味，2025 伪日语热词）、`x-no-xiao-qu`（\<X\>の小曲，B站循环歌单标题格式）、`e-jing-jing`（哦鲸鲸，大肥鱼/DeepSeek 娘宇宙谐音敷衍语）、`kou-ya`（口牙，《银魂》拆字卖萌梗）、`chong-zhu-x-rong-guang`（重铸\<X\>荣光，我辈义不容辞，ShowMaker S10 台词定式）、`ni-shen-me-guan-jun`（你什么冠军，LoL 荣誉回怼定式）；复审追加 `mo-le`（魔了，魔怔/入魔的压缩说法）、`we-are-falcons`（FALCONS 战队口号）、`o-hou-hou`（哦齁齁齁，叠用笑声；单字「齁」不是梗）、`xia-ku-le`（吓哭了，c_104502 与 c_77419 同族）。
- **噪音误判纠正**：`c_90241`（head 就是「何意味」）在 11-28 批被判 `not-meme`（普通疑问/口癖），属误判；本轮按同形证据升级并入 `he-yi-wei`，原两条噪音负例（q-0270/q-0271）随删除。
- 操作员裁定：「绝了」（c_56792）本轮不入集；「强强」属镜像梗「！？XX？！」家族但只有单形证据，暂缓（c_69023 → `excluded`）；每族正例必须能由 matcher 字面覆盖，负例不得含其他家族金标形式。
- 出题（T13 42 条 + T14 28 条：10 族 × 3 正 + 4 负，每族 ≥2 硬负例）：本轮由 root agent 依操作员确认出题并机械校验；含 6 条 `constraint-dependent` 负例（口牙/超大杯/魔了×2/吓哭了/…）。

## 命令

```sh
export CURATOR_BENCH_ROOT=benchmarks/curator-v3
export CURATOR_GOLD_DIR=benchmarks/candidate-judgment-v6

npx tsx scripts/curator-seed.ts --export
npx tsx scripts/curator-queries.ts merge
npx tsx scripts/curator-queries.ts check
npx tsx scripts/curator-run.ts init --run-id R --model M
npx tsx scripts/curator-perfect.ts --run perfect
npx tsx scripts/curator-run.ts judge --run-id R --finish-reason X
npx tsx scripts/curator-run.ts verify --run-id R
npx tsx scripts/curator-score.ts --run R
```

PowerShell 用 `$env:CURATOR_BENCH_ROOT=...` / `$env:CURATOR_GOLD_DIR=...`。

## 验证边界

- 查询集机械校验已通过：532 条、38 家族、噪音覆盖 154/154；6 条普通用法负例标记为 `constraint-dependent`，由满分库不收录裸「超大杯」/「口牙」带 `forbid_inner`/「魔了」「吓哭了」带 `forbid_context` 的 matcher 兜住。查询总量护栏由 200–500 扩至 200–600（`docs/benchmark-v5-curator.md` 已同步）。
- 空库/满分库基线已验收（见上表）；verify 同库快照逐字节一致 ×2。不运行答题模型。
- v1/v2 的既有基线与模型成绩保留，不被本版本覆盖。
