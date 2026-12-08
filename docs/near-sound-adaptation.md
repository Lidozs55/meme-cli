# 中文语音与谐音匹配架构设计

> 状态：设计定稿（v2）；Phase 1–5 已实现（2026-12-08，见 §7 实施记录与校准结果）。允许对现有匹配管道与 `MatcherSpec` 进行破坏性重构。

## 1. 目标与边界

**解决**：中文网络梗的同音/近音替换（`伟大无需多言` ↔ `味大无需多盐`、`好猫` ↔ `豪猫`、`好像串了` ↔ `好像穿了`）、骨架固定段谐音（`最<ent>的一集` ↔ `最<ent>的一鸡`、`已严肃<ent>` ↔ `已严素<ent>`）、以及汉英混排的局部拼音首字母缩写（`伟大无需dy`）。

**边界与跨语种造词策略**：
- **语义/拟人造词**（`谷谷歌歌` ↔ `Gemini`）、**单字梗**（固定汉字数 $\le 1$）与**纯拉丁全缩写**（`kskbl`、`kksk`、`xswl`）：不做自动扩散，走显式 `lex` 别名。
- **跨语种空耳**（`heavy god` ↔ `还未尬到`、`Claude` ↔ `克劳德`）：跨语种属于多对多音节对齐（1 英文词对 2–3 汉字），实时匹配层不引入高危的英汉 DTW 模糊对齐，而是**两步解决**：
  1. **读路径（当前落地）**：在 `lex` 显式登记主空耳对（如 `["Claude大小姐", "克劳德大小姐"]`），其中文侧立即自动继承本套连续语音模型（`克劳的/科劳德大小姐` 全部自动命中，无需二次穷举）；
  2. **写路径（Phase 5 跨语种空耳发现）**：离线英语读音（CMUdict ARPAbet 为主、未登录词自然拼读兜底 → 近似无调汉语拼音音节映射，如 `heavy god` → `hei wei ga de`）+ 归一化音节编辑距离（允许 1 英词对齐 1–3 汉字音节），**仅用于 `surf` 候选关联提示（`related: [{ type: 'transliteration' }]`）与 `induct` 别名建议**，不直接进入实时自动匹配。**实现约定**：专名守卫——单个 ≤3 字母短串、无元音字母的缩写、小写且被 CMUdict 收录的普通词不作空耳候选（借词如 `coffee` 走显式 `lex` 别名）；混合脚本（`Claude大小姐`）暂不参与；门槛 `TRANSLIT_MIN_SCORE = 0.66`（标定见 §7）。

---

## 2. 统一数据表示：富 Cell 流（`AnalyzedText`）

在统一的**归一化字级单元流**上按需挂载语音与分词属性，替代当前分散在 `tokenize.ts` / `skel.ts` / `extract.ts` 的切分逻辑。谐音会破坏 jieba 分词边界，因此语音必须挂在字级 Cell 而非词级 Token 上。

```ts
export interface RichCell {
  kind: 'han' | 'ascii' | 'slot' | 'punct'
  surface: string          // 汉字为单字；ascii 为连续字母数字；slot 如 <num>/<emo>/<at>/<url>
  start: number            // 原文起始偏移
  end: number              // 原文结束偏移
  // 以下仅 kind === 'han' 时惰性填充（基于 pinyin-pro，整句单次注音）
  py?: string              // 上下文消歧后的无调首选拼音
  tone?: number            // 首选声调 1-4，轻声 0
  pyAll?: string[]         // 该字全部无调读音（应对生造谐音词的词典误消歧）
  fuzzy?: string[]         // 模糊音归并码集合
  initial?: string         // 拼音首字母（a-z），供局部首字母缩写对齐
}

export interface AnalyzedText {
  raw: string
  getCells(): RichCell[]
  ensurePhonetic(): void
  getWordSpans(): Array<[number, number]> // 惰性 jieba 分词边界（forbid_inner 与 <ent> 槽位复用）
}
```

- **缓存约束**：整句 `AnalyzedText` 缓存必须实现为**有界 LRU（按 `raw` 串，默认上限 4096）**，防止扫描大语料湖时内存无界增长。
- **多音字原则**：模式侧编译期确定唯一目标读音（支持 `matcher.phonetic` 覆写）；文本侧保留 `py` 与 `pyAll`。**固定汉字数 $\ge 3$** 时允许回退命中 `pyAll`（统一按同音异调 `0.75` 计分）；固定汉字数 $= 2$ 仅比对 `py`。

---

## 3. 连续语音评分模型（陡峭权重余量版）

语音匹配全库稳定开启，通过**陡峭逐字权重 + 联合单元长度曲线 + 单一强弱参数 $\alpha$** 连续调控。

### 3.1 逐字权重 $w(p_i, t_i)$

| 级别 | 判定条件 | 权重 $w$ | 惩罚 ($1-w$) | 说明 |
| :--- | :--- | :---: | :---: | :--- |
| **字面原字 / 硬锚点 / 槽位** | `surface` 相同，或非汉字锚点/槽位硬匹配 | `1.00` | `0.00` | 精确命中 |
| **同音同调** | `py` 与 `tone` 均一致 | `0.90` | `0.10` | 如 `言` ↔ `盐`、`尾` ↔ `伟`、`须` ↔ `需` |
| **同音异调** | 无调 `py` 一致（含 `pyAll` 命中） | `0.75` | `0.25` | 如 `伟` ↔ `味`、`好` ↔ `豪`、`串` ↔ `穿` |
| **模糊近音** | `fuzzy` 归并码一致 | `0.50` | `0.50` | 锁定三组：`zh/z, ch/c, sh/s`、`ang/an, eng/en, ing/in`、`n/l`（**不含 `f/h`**） |
| **首字母缩写** | 文本 `ascii` 字符（小写）等于 `p.initial` | `0.25` | `0.75` | 仅限局部缩写对齐（见下） |
| **不匹配** | 其余情况 | `0.00` | — | **硬底线：任一位置为 `0` 直接否决整串** |

- **首字母对齐约束**：文本中连续 `ascii` Cell 与模式中连续汉字段对齐时，按单字符拆开逐位比对 `p.initial`（每位 `0.25`）。纯全缩写均分仅 `0.25`，默认不会误撞随机英文词。

### 3.2 联合长度 $L$ 与动态门槛 $\theta(L, \alpha)$

- **有效单元数 $L$**：固定汉字数 $L_{\text{han}}$ + 非汉字硬锚点数（如英文词 `Claude`）+ 骨架槽位数（如 `<ent>`，整槽计 1 个单元，按现行语义吞 1–3 个 jieba token、槽内不计分，匹配后计 `1.0`）；标点不计入 $L$。
- **整串得分**：$S = \frac{1}{L}\sum_{i=1}^{L} w(p_i, t_i)$。
- **动态门槛**（$\alpha \in [0, 1]$，默认 `0.5`）：

$$\theta(L, \alpha) = 1 - \alpha \cdot \text{tol}(L), \qquad \text{tol}(L) = \begin{cases} 0 & L_{\text{han}} \le 1 \\ 0.70 \cdot \bigl(1 - e^{-0.55(L - 1)}\bigr) & L_{\text{han}} \ge 2 \end{cases}$$

> 门控不变量：$L_{\text{han}} \le 1$ 强制 $\text{tol}=0$，确保单字梗即使带槽位（如 `<ent>典`）也不会被绕过防线。

### 3.3 算例验算（默认 $\alpha = 0.5$）

| 词条 ($L$ / $L_{\text{han}}$) | 输入文本 | 逐单元权重构成 | 得分 $S$ | 门槛 $\theta$ | 余量 | 结果 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `豪猫` (2/2) | `蚝猫` | `0.90 + 1.00` | `0.950` | `0.852` | `+0.098` | **命中** |
| `豪猫` (2/2) | `蚝貓` | `0.90 + 0.90` | `0.900` | `0.852` | `+0.048` | **命中** |
| `豪猫` (2/2) | `蚝锚` | `0.90 + 0.75` | `0.825` | `0.852` | `-0.027` | **拒识** |
| `豪猫` (2/2) | `好猫` | `0.75 + 1.00` | `0.875` | `0.852` | `+0.023` | **命中** |
| `豪猫` (2/2) | `号毛` | `0.75 + 0.75` | `0.750` | `0.852` | `-0.102` | **拒识** |
| `太典了` (3/3) | `太癫了` | `1.00 + 0.75 + 1.00` | `0.917` | `0.767` | `+0.150` | **命中** |
| `已严肃<ent>` (4/3) | `已严素鉴赏` | `1.00 + 1.00 + 0.90 + 1.00` | `0.975` | `0.717` | `+0.258` | **命中** |
| `Claude大小姐` (4/3) | `Claude大笑姐` | `1.00 + 1.00 + 0.75 + 1.00` | `0.938` | `0.717` | `+0.221` | **命中** |
| `好像串了` (4/4) | `好像穿了` | `1.00*3 + 0.75` | `0.938` | `0.717` | `+0.221` | **命中** |
| `俺也一样` (4/4) | `我也一样` | `w(俺,我) = 0` | 否决 | `0.717` | — | **拒识** |
| `伟大无需多言` (6/6) | `味大无需多盐` | `1.00*4 + 0.75 + 0.90` | `0.942` | `0.672` | `+0.270` | **命中** |
| `伟大无需多言` (6/6) | `尾达无须多盐` | `0.90 + 0.75 + 1.00 + 0.90 + 1.00 + 0.90` | `0.908` | `0.672` | `+0.236` | **命中** |
| `伟大无需多言` (6/6) | `味大无须多羊` | `1.00*3 + 0.75 + 0.90 + 0.50` | `0.858` | `0.672` | `+0.186` | **命中** |
| `伟大无需多言` (6/6) | `伟大无需dy` | `1.00*4 + 0.25*2` | `0.750` | `0.672` | `+0.078` | **命中** |
| `伟大无需多言` (6/6) | `伟大wxdy` | `1.00*2 + 0.25*4` | `0.500` | `0.672` | `-0.172` | **拒识** |
| `伟大无需多言` (6/6) | `伟大无需多吃` | `w(言,吃) = 0` | 否决 | `0.672` | — | **拒识** |

> **校正记录（2026-12-08）**：`豪猫` ← `蚝锚` 原稿写 `0.90 + 0.90 = 0.900` 命中，与 §2「模式侧唯一目标读音」矛盾——pinyin-pro 对 `猫` 的默认读音是 `māo1`（`má` 仅在 `猫腰` 等语境），而 `锚` 是 `máo2`，应为同音异调 `0.75`、整串 `0.825 < 0.852` **拒识**。要让该行命中需词条显式覆写 `phonetic: {"猫": ["mao2"]}`。原稿的出题本意（“0.90+0.90”）由 `蚝貓`（`háo` + `māo`，音调一致）承担，见上表第 2 行。

### 3.4 三层参数优先级

`--phonetic`（CLI 运行时，`lookup` / `surf`） **>** `matcher.phonetic_strength`（词条级） **>** `config.phonetic_strength`（config.json 顶层，全局默认 `0.5`）。
- `--phonetic 0` 强制全局关闭（覆盖一切词条级配置），确保紧急回退与消融实验绝对可靠。
- 解析实现见 `src/match/pipeline.ts` 的 `resolveAlpha()`；输入被裁剪到 `[0,1]`。

---

## 4. 匹配管道与 Schema 破坏性重构

### 4.1 `MatcherSpec`（Discriminated Union + 迁移规则）

```ts
export type InteractionSide = { lex?: string[]; skel?: string[] }

export type PatternSpec =
  | { kind: 'lex'; terms: string[] }
  | { kind: 'skeleton'; tokens: string[] }
  | { kind: 'interaction'; trigger: InteractionSide; response: InteractionSide }

export interface MatcherSpec {
  patterns: PatternSpec[]
  constraints: Constraints
  phonetic?: Record<string, string[]>  // 可选：term/片段 → 逐字拼音覆写（仅编译期生效）
  phonetic_strength?: number           // 可选：覆盖全局 α
  exclude_surface?: string[]           // 可选：仅否决 Tier 2 语音命中，不影响 Tier 1 字面命中
}
```

- **迁移兼容**：DB 读取层兼容旧扁平字段（`trigger_terms → trigger.lex`、`trigger_tokens → trigger.skel`，`response` 同理）；同步更新 [models.ts](file:///d:/Code/meme-cli/src/models.ts) 的 `SCHEMA_DOC` 与 [index.ts](file:///d:/Code/meme-cli/src/index.ts) 手册。

**实现约定（原稿未写死，实施时定）**：
- `phonetic` 值接受数字声调（`"mao2"`）或注音符号（`"māo"`），也接受无调（`"mao"` → 只能命中同音异调 0.75）；键长度必须等于键内汉字数，否则 `validateAndCompile` 报 `MatcherError`；多个键重叠时后写优先。
- `exclude_surface` 比对的是**命中文本 span**（原文，大小写不敏感），只否决 Tier 2。
- `InteractionSide` 的 `lex` 与 `skel` 同时给出时 `skel` 优先（沿旧 `matchTokensTerms` 语义）；两侧都空在编译期拒绝。
- `RelatedRef.type` 扩为 `same_form | derived | related | homophone | transliteration`（§5.2 的候选同音关联、§5.3 的跨语种空耳关联用）。

### 4.2 统一 4-Tier Pipeline

| Tier | 来源 | 置信度 | 执行路径 |
| :---: | :--- | :---: | :--- |
| **1** | 字面精确（`lex` / `skeleton` $S=1.0$） | `0.95` / `0.90` | `lex` 走 `raw.indexOf` 快路径；`skeleton` 走 `RichCell[]` |
| **2** | 连续语音（`lex` / `skeleton` $\theta \le S < 1.0$） | `0.72 + 0.18 * S` | 复用同一 `CellMatcher`（支持按首音/锚点倒排预过滤） |
| **3** | 交互位（`interaction`） | `0.80` | trigger/response 内部复用 `CellMatcher` |
| **4** | 向量兜底（`vector`） | `≤ 0.70` | 维持现有 `vetoed` 约束否决集逻辑 |

- Tier 1–3 命中均返回原文 `[start, end]`，统一过 `checkConstraints`；`exclude_surface` **仅否决 Tier 2**。
- `MatchHit` 新增可选字段 `phonetic_score?: number`。
- **Tier 消费方同步更新**：[src/index.ts](file:///d:/Code/meme-cli/src/index.ts)、[README.md](file:///d:/Code/meme-cli/README.md)（记 breaking note）、[tests/test-matchers.test.ts](file:///d:/Code/meme-cli/tests/test-matchers.test.ts)、[scripts/chat-sim.ts](file:///d:/Code/meme-cli/scripts/chat-sim.ts)、[src/cli/commands.ts](file:///d:/Code/meme-cli/src/cli/commands.ts)。

**实现约定**：
- 骨架任意槽（`<ent>/<any>`）沿旧正则语义吞 1–3 个 jieba token，且允许起止于 token 中部（旧 `[^\x00]+(SEP[^\x00]+){0,2}` 的字符级回溯）；硬槽 `<num>/<emo>/<at>/<url>` 按单元 surface 精确匹配。
- 字面 ASCII 段整段计 1 个硬锚点（`Claude`）；文本侧 ASCII 段只有在长度等于被对齐的连续汉字段时才逐位比对首字母（每位 0.25），长度不等直接 0。
- 标点不计入 L 且**阻断**字面（与旧骨架正则一致）；空白不产生单元（跨空格仍可命中，与旧归一化 token 流一致）。
- Tier 2 起点用倒排索引预过滤（`AnalyzedText.getStartIndex()`：首音类 `h:` / ASCII `a:` / 标点 `p:` / 槽位 `s:` / 字面 `x:`）；整句分析结果按 raw 串走 4096 上限 LRU。
- `lex` 的 Tier 1 快路径仍是 `raw.indexOf`；CellMatcher 跑出 `S=1.0`（大小写/空白等价）时同样归 Tier 1（置信 0.95）。
- 约束作用域沿用旧行为：lex 命中过完整 `checkConstraints`（含 `forbid_inner`/位置约束）；骨架与交互 span 跨 token，只过 context 约束（forbid/require），`forbid_inner`/位置约束是词法语义。

---

## 5. 写路径协同与工程约束

1. **语料湖回测（Phonetic Diff）**：`meme add/iterate` 编译期扫描**复用 `backtest.negatives` 采样 + 阈值**，不扫 400MB 全量湖（全量扫描仅保留显式 CLI 开关）；单独汇报 Tier 2 新增命中供审计。**实现**：`BacktestResult` 增加 `phonetic_hits / phonetic_false_positives / phonetic_samples`，`backtestToDict` 与 `meme add/iterate` 人读回执同步；全量扫描开关为 `--full-phonetic-scan`（`fullScanPhonetic()`），结果落 `phonetic_full_scan`。
2. **`surf` 发现侧协同**：`scanTexts` 切到新 4-Tier Pipeline，Tier 2 命中的新字面自动计入 `wild_freq_30d` 并上报观察变体（不污染 `aliases`）；`extract` 对 $L_{\text{han}} \ge 4$ 且无调拼音一致的未知候选标注 `related: [{ type: 'homophone' }]` 并折叠聚合。**实现**：`scanTexts` 第三返回值单独给出 Tier 2 摘录，surf 动态区标注「谐音形态」；同音关联在 `detect/signals.ts updateRelated()`（按候选 head 去声调拼音键与词条 name/alias 精确相等，`L_han ≥ 4`，同 id 折叠、只加提示不写 aliases）。
3. **Benchmark 标定**：在 `curator-v3` 补充 `phonetic` 与 `homophone-neg` 切片，扫描 $\alpha \in [0, 1]$ 的 PR 曲线标定最终默认参数。**实现偏差**：curator-v3 的机械校验要求正例 text 含家族金标形式，谐音正例天然不满足；为不改变该基准“字面覆盖”语义与历史可比性，phonetic/homophone-neg 切片落在 `benchmarks/phonetic-v1/`（匹配器层），由 `scripts/phonetic-sweep.ts` 逐 α 评估；curator-v3 的 703 条查询与历史成绩不受影响。标定结果见 §7。
4. **跨语种空耳发现（Phase 5）**：`src/phonetic/arpabet.ts`（CMUdict 懒加载 + 拼读兜底 + 音节切分）与 `src/phonetic/translit.ts`（统一混排片段流 `parseSegments` + 1 词对 1–3 汉字音节/汉字 1 对 1 的加权编辑距离，打通 `Claude大小姐` ↔ `克劳德大小姐`）；写路径接入 `src/detect/translit.ts` 的 `transliterationRefs()`（`surf` 候选关联）与 `transliterationSuggestions()`（`induct` 回执 `transliteration_suggestions` + 审计，不写 aliases、不改 entry schema）；`surf/present.ts` 候选行标注「音译？」。标定切片 `benchmarks/transliteration-v1/` + `scripts/transliteration-sweep.ts`。
5. **上游读音预处理**：`validateAndCompile()` 在 `add`/`edit` 时将字面片段的编译期读音预存入 `matcher.compiled_readings`（含 `phonetic` 覆写），`CompiledMatcher` 直接消费，跳过读路径冷启动注音；`candidates` 持久化 `phonetic_key`（纯汉字去调键或混排音节键），`signals` 同音/音译关联直接复用。

---

## 6. 分阶段实施路线

1. **Phase 1 — 语音与流底座** ✅：`pinyin-pro@3.29.5`；`src/phonetic/{pinyin,cells}.ts` 与 `AnalyzedText`（4096 有界 LRU）/`RichCell[]`；单测覆盖多音字、模糊音、首字母、标点/槽位边界（`tests/test-phonetic.test.ts`）。
2. **Phase 2 — 匹配器与管道重构** ✅：`MatcherSpec` discriminated union + 旧 DB/旧 entry 读兼容（`normalizeMatcherSpec/parseMatcherSpec`）；`src/match/units.ts` CellMatcher（加权 DFS + 起点倒排索引）与 4-Tier `pipeline.ts`；三层 `phonetic_strength`、`exclude_surface`、`phonetic_score`；Tier 消费方全部同步（`commands.ts`、`backtest.ts`、`inductor.ts`、`signals.ts`、`surf/run.ts`、`index.ts` 手册、README）。
3. **Phase 3 — 回测与 `surf` 协同** ✅：backtest Phonetic Diff 三字段 + `--full-phonetic-scan`；`scanTexts` 上报 Tier 2 摘录；候选同音 `related: homophone`。
4. **Phase 4 — 实证标定与压测** ✅（标定见 §7）：`benchmarks/phonetic-v1/` 切片 + `scripts/phonetic-sweep.ts`；真实库 α 扫描确认默认 `0.5`。
5. **Phase 5 — 跨语种空耳发现（写路径）** ✅：`cmu-pronouncing-dictionary@3.0.0` 懒加载 + 拼读兜底、ARPAbet → 拼音近似音节、1 词对 1–3 汉字音节加权编辑距离；接入 `surf` 候选关联（`related: transliteration`，候选行显示「音译？」）与 `induct` 回执/审计的 `transliteration_suggestions`；未改动实时 `CellMatcher`。标定见 §7。

---

## 7. 实施记录与 α 标定（2026-12-08）

- **默认参数**：`config.phonetic_strength = 0.5`（`ResolvedConfig.phoneticStrength`，config.json 顶层；越界即 `MEME_CONFIG_INVALID`）。
- **标定数据**：`~/.meme/memes.db` 77 个 matcher 词条；随机负例 500 条（seeded）；切片 23 条（`benchmarks/phonetic-v1/cases.jsonl`）。
- **α 曲线**（`npx tsx scripts/phonetic-sweep.ts --negatives 500`）：

| α | 切片通过 | 负例语音误报 | 误报率（任意词条命中/条） |
| --- | ---: | ---: | ---: |
| 0 | 10/23 | 0 | 0.00% |
| 0.25 | 20/23 | 5 | 1.00% |
| **0.5（默认）** | **23/23** | **13** | **2.60%** |
| 0.75 | 22/23 | 13 | 2.60% |
| 1 | 18/23 | 21 | 4.20% |

- **结论**：`0.5` 是拐点——2 字同音异调（`好猫`→`豪猫`，S=0.875）与 6 字局部缩写（`伟大无需dy`，S=0.75）都只在 α≥0.5 放行；α=0.75 会把原稿拒识的 `蚝锚`（S=0.825）放进来且误报不降；α=1 误报翻倍。聚合误报率 2.6% 是“任意词条命中”口径（77 词条 × 500 条），单条词条的负例误报远低于 `backtest.max_fp=0.02` 的门槛。
- **已知误报形态**：`魔了` ← `磨了`（同音同调，S=0.95，无法用权重区分，需要时用 `exclude_surface: ["磨了"]`）；`牢师` ← `老师`（2 字异调 S=0.875，可用 `exclude_surface` 或词条级 `phonetic_strength: 0`）。这正是 `exclude_surface` 与词条级 α 存在的理由。

### 7.1 跨语种空耳标定（Phase 5）

- **读音来源**：`cmu-pronouncing-dictionary@3.0.0`（ISC；135,155 条键，含 9,109 个 `word(2)` 变体，`index.js` 4.69MB，按需 `import()`）。真实语料抽样（候选头 + 词条名/别名 + 5,000 条评论）共 1,391 个拉丁 token，CMUdict 未收录 740 个（53.2%），且长词 OOV 集中于新造专名（`deepseek/kimi/qwen/grok`）——因此词典只作主读音，未登录词走自然拼读兜底，不维护异常表。
- **标定切片**：`benchmarks/transliteration-v1/cases.jsonl`（6 正例 + 17 负例）；`npx tsx scripts/transliteration-sweep.ts`。
- **θ 扫描**：θ ∈ [0.66, 0.70] → 23/23；正例最低 `heavy god` 0.713、`Mujica` 0.717；负例最高 `Follow` 0.650（S=0.65 的普通词被专名守卫与门槛双重挡住）。默认 `TRANSLIT_MIN_SCORE = 0.66`。
- **真实库负例**：1,027 个英文候选头 × 158 个中文词条 = 162,266 对，θ=0.66 命中 **0 对**（θ=0.5 也仅 29 对，0.02%）。
- **已知边界**：小写且被词典收录的普通词（`baby/coffee`）与短缩写（`UI/Pro`）不触发提示，借词走显式 `lex` 别名；`Niko` 按词典读音 `ni-kou`（日常/梗用读法），如词条写作「尼科」仍可得 0.85；`Claude大小姐` ↔ `克劳德大小姐` 混排已通过统一片段流支持。
