# meme —— 梗百科操作手册与策展规范（双端共用）

一句话：`lookup` 理解别人在玩什么梗，`add` 收录新梗，`surf` 策展发现，`search` 模糊回忆。
梗库不限来源：群聊、直播、任何文本里的梗都能 lookup 与收录；surf 只是 B站采集端（并顺手认领群聊采集池）。

## 判定主判据（先判断，再看统计）

1. **形成时间**：这种表述此前不存在、近期才出现吗？管道不自动判断形成时间。
2. **典故或公式**：它承载事件引用，或有可自由填槽的公式吗？
3. **新惯用用法**：它是旧词的新用法吗？词类（话题词/普通词/泛夸）不是主要判据。

统计门只负责把值得看的条目送上来：话题词和普通词也可能过门；★只表示待人工判断，不表示已确认是梗。

## 决策树

- 群里有人发了句摸不着头脑的话 → `lookup "<text>"`（命中返回 `hits[]`，含玩梗卡，可直接接梗）
- `lookup` miss（合法答案，非错误）→ 确认是梗后写 entry JSON，执行 `add`（`observing` 入库）
- “那个……的梗叫什么来着” → `search "<情境描述>"`（BM25+向量混合）
- 要看完整卡/词源/演化/审计 → `show <id|名> --level full`
- 发现已收录词条归纳错了 / matcher 漏报变体 → 写修订版 entry JSON，执行 `iterate <mid>`
- 想知道 B站正在发生什么梗 → `surf`（执行一轮并呈现当前过门条目）
- 只想看当前窗口过门条目 → `check`（只读，不推进轮次）
- 确认是噪音 → `ban <精确词头...>`；误封 → `allow <精确词头...>`

## 核心规律与约束

- **4-Tier 置信分层**：
  - Tier 1 字面精确：lex 0.95 / skeleton 0.90
  - Tier 2 连续语音：0.72–0.90（门槛随长度与 α 变化，单字梗不扩散）
  - Tier 3 交互位：0.80（必须提供会话上文行，无上文永不触发）
  - Tier 4 向量兜底：≤0.70（向量命中建议 `show` 核对）
- **跨语种空耳**：只做发现提示（`related: transliteration` 与 `transliteration_suggestions`），不自动写入 aliases。
- **语用安全**：`observing` 词条可安全用于理解；表达使用前看卡片的 `taboo`/`aggression`。
- **matcher 宁窄勿宽**：误报比漏报更糟。单字梗 `constraints.forbid_inner` 必须为 `true`。
- **跨语言读音引擎标识**：派生读音缓存由 `kv_meta.phonetic_engine` 标识（TS 为 `ts:pinyin-pro`，Python 为 `py:pypinyin`）。跨引擎挂载同一 `.db` 时自动忽略库内 `compiled_readings` 并回退运行时计算，或调用 `rebuild_phonetic_cache` / `rebuildPhoneticCache` 在单事务内按本端词典重建。
- **家族收口**：同一梗的多形态只建一个 entry，用 `aliases` 收变体；重名报 `MEME_DUPLICATE` 时走 `iterate` 修订。
- **精确封禁**：`ban` 按精确归一化词头跨通道生效，不做子串封禁。
- **离线评测隔离**：`benchmarks/` 的人工标签只用于离线评估，严禁进入运行时词表、规则或提示。
