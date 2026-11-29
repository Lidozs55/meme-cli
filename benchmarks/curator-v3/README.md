# curator-v3 —— 2026-11-27/28/29 surf 累积定稿

`curator-v3` 是 `curator-v2` 的独立累积版，保留 v1/v2 数据与成绩。金标源为 [`candidate-judgment-v6`](../candidate-judgment-v6/)，候选来自 2026-11-27/28/29 七轮 B站 surf 增量（round 26–32）。

> 当前状态：**基线已验收，未跑模型评测**。等 benchmark 基本定稿后再进行大规模测试。

## 数据

- 种子候选：169 行，无金标字段。
- 家族：28 个（v2 的 13 个 + 11-28 批 9 个 + 11-29 批 6 个）。
- 噪音候选：155 个（`candidate_verdict=not-meme`，含真家族的截断候选头）。
- 查询：464 条 = 28 家族（2–3 正 + 3–4 负）+ 155 噪音候选 ×2。
- 排除在评分外：39 个暂缓/存疑 cid，见 [`excluded.json`](../candidate-judgment-v6/excluded.json)。

## 基线（2026-11-29 验收）

| run | P | R | F1 | family_pass | noise_pass |
|---|---:|---:|---:|---|---|
| empty | 0 | 0 | 0 | 0/28 | 155/155 |
| perfect | 1.000 | 1.000 | 1.000 | 28/28 | 155/155 |

满分库 28 个词条全部经 wrapper 真实 `add`、backtest 全过；空库/满分库同库快照重跑逐字节一致。known note：q-0065（极其极其极其正例）文本含「没绷住」，被 beng 词条额外命中——只记 extra_hits，不改判定。

## 本轮新增 9 个家族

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

## 本轮明确排除/回退

- `AI味`：操作员判非梗，只作噪音负例。
- `此乃何物 / 这乃何物 / 不知天地为何物`：操作员回退，暂缓，不入金标。
- `够童`：语义/来源无法拿准，暂缓。
- `玩<X>抓不到<Y>`：明日方舟卫戍协议梗，Y 是 X 体系重要角色，“抓”=获取；证据不足暂缓。
- `<N>个<X>可以合成一个<Y>`：Y 是同领域更强但显然不能直接合成的事物；证据不足暂缓。

## 2026-11-29 增量（第 32 轮 surf）

- 新增 6 家族：`hao-mao`（豪猫，好猫谐音变体——只收「豪猫」，「好猫」仅 aliases 收口不进 matcher）、`xi-kang`（细糠）、`qi-xiao`（气笑）、`you-dian-dong-xi`（有点东西）、`x-jie-jin-qu`（\<X\>节金曲，原 excluded 毕业升级）、`beng`（没绷住家族以两条 sibling 证据入集：c_91053/c_72956）。
- `excluded` 毕业：豪猫（c_67331）、〈X〉节金曲（c_79204）证据补足升级收录；〈X〉我记下的候选已被低价值早清收割，留观状态未变。
- 操作员裁定：「我复活」（c_73395）不算梗，不入集；细糠/气笑/有点东西为存量惯用语确认收录。
- 出题（T9–T12，82 条）：出题与复核均由独立 subagent 完成（glm-5.3-flash，未显式传参）；复核含 19 词条真 matcher 满分模拟 82/82 通过。难题混淆点均为证据可解释的真实对照（好猫/豪猫同词面、儿童金曲无节槽、精疲力竭包含非命中等）。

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

- 查询集机械校验已通过：464 条、28 家族、噪音覆盖 155/155；2 条“超大杯”普通容器负例标记为 `constraint-dependent`，由满分库不收录裸“超大杯”的 matcher 兜住。查询总量护栏由 200–400 扩至 200–500（`docs/benchmark-v5-curator.md` 已同步）。
- 空库/满分库基线已验收（见上表）；不运行答题模型。
- v1/v2 的既有基线与模型成绩保留，不被本版本覆盖。
