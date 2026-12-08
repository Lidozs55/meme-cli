# transliteration-v1 —— 跨语种空耳标定切片（Phase 5 写路径）

`curator-v3` 是答题 agent 基准，`phonetic-v1` 是中文内部谐音切片；本目录是**英汉空耳发现**的标定集：

- 用途：验证「英文词（CMUdict 读音 / 拼读兜底）→ 近似拼音音节」与中文侧「1 词对 1–3 汉字音节」对齐相似度的门槛（`TRANSLIT_MIN_SCORE`）。
- 只服务写路径：`surf` 候选关联（`related: [{ type: 'transliteration' }]`）与 `induct` 别名建议；不进实时 `CellMatcher`、不自动写 `aliases`。
- 正例是**音译/空耳**（`Claude` ↔ `克劳德`、`heavy god` ↔ `还未尬到`）；借词约定（`coffee` ↔ `咖啡`）与普通英文词（`play`）不参与——前者走显式 `lex` 别名，后者被「专名信号」守卫排除（大写/未登录词/多词/含数字；无元音与 ≤3 字母短串视为缩写）。

## 字段

| 字段 | 说明 |
| --- | --- |
| `id` | `tl-*` 正例 / `tn-*` 负例 |
| `en` | 英文侧（候选头或词条名/别名） |
| `zh` | 中文侧（纯汉字词条名/别名） |
| `expect` | `hit`（S ≥ θ）/ `miss`（S < θ） |
| `note` | 出题依据 |

## 运行

```sh
npx tsx scripts/transliteration-sweep.ts [--cases benchmarks/transliteration-v1/cases.jsonl] [--threshold 0.66]
```

输出逐条得分与 θ 扫描。2026-12-08 实测（23 条）：

- θ ∈ [0.66, 0.70] 全部 23/23 通过；正例最低 `heavy god` 0.713、`Mujica` 0.717；边界负例 `Follow` 0.650。
- 真实库负例扫描：1027 个英文候选头 × 158 个中文词条 = 162,266 对，S ≥ 0.66 为 **0 对**（S ≥ 0.5 也仅 29 对，0.02%）。
- 默认 `TRANSLIT_MIN_SCORE = 0.66`：误提示为零，同时保住 `heavy god` 一类 2 词空耳。
