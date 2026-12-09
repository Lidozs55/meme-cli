/** 语音层与 4-Tier 管道：3.3 算例（含已确认修正）、多音字门槛、首字母、α 优先级、迁移兼容。 */
import { describe, expect, it } from 'vitest'
import { CompiledMatcher, lookup, matchCompiled, resolveAlpha, scanTexts } from '../src/match/pipeline.ts'
import { compileLiteral } from '../src/match/units.ts'
import { analyze, analysisCacheSize, clearAnalysisCache, ANALYSIS_LRU_MAX } from '../src/phonetic/cells.ts'
import { fuzzyOverlap, fuzzyVariants, parseOverrideReading, readCharSequence, toneStrippedKey } from '../src/phonetic/pinyin.ts'
import { parseMatcherSpec, type Constraints, type MatcherSpec, type Meme } from '../src/models.ts'
import { validateAndCompile, MatcherError } from '../src/induct/compileMatcher.ts'
import { save as saveMeme } from '../src/entries.ts'
import { get as getCand, upsertFromSignal } from '../src/candidates.ts'
import { runBacktest, fullScanPhonetic } from '../src/induct/backtest.ts'
import { runAddEntry } from '../src/induct/inductor.ts'
import { homophoneRefs } from '../src/detect/signals.ts'
import { makeCfg, makeMeme, matcher, noEmbed, openDb, pattern, seedComments } from './helpers.ts'

const lexMeme = (
  id: string, terms: string[], extra: Partial<MatcherSpec> = {}, cons?: Constraints, className: Meme['class'] = 'word',
) => makeMeme({
  id, name: terms[0], class: className,
  matcher: matcher([pattern({ kind: 'lex', terms })], cons, extra),
})

const hitOf = (m: ReturnType<typeof makeMeme>, text: string, opts: { cli?: number; config?: number } = {}) =>
  matchCompiled(new CompiledMatcher(m, opts), text, null)

describe('算例（§3.3，含已确认修正）', () => {
  const cases: Array<[string, string, number | null, boolean]> = [
    ['豪猫', '蚝猫', 0.95, true],
    // 猫默认读音 māo1、锚 máo2 → 同音异调 0.75，整串 0.825 < 0.852：拒识
    ['豪猫', '蚝锚', 0.825, false],
    ['豪猫', '好猫', 0.875, true],
    ['豪猫', '号毛', 0.75, false],
    // 音调一致的正字替换（出题原意）：蚝 háo2 / 貓 māo1
    ['豪猫', '蚝貓', 0.9, true],
    ['太典了', '太癫了', 0.9167, true],
    ['好像串了', '好像穿了', 0.9375, true],
    ['俺也一样', '我也一样', null, false],
    ['伟大无需多言', '味大无需多盐', 0.9417, true],
    ['伟大无需多言', '尾达无须多盐', 0.9083, true],
    ['伟大无需多言', '味大无须多羊', 0.8583, true],
    ['伟大无需多言', '伟大无需dy', 0.75, true],
    ['伟大无需多言', '伟大wxdy', 0.5, false],
    ['伟大无需多言', '伟大无需多吃', null, false],
    ['Claude大小姐', 'Claude大笑姐', 0.9375, true],
    // 原 phonetic-v1 边界回归用例（已并入单元测试）
    ['豪猫', '蚝猫真可爱', 0.95, true],
    ['好像串了', '好像创了', 0.875, true],
    ['豪猫', '耗毛', null, false],
    ['好像串了', '好像串门了', null, false],
    ['克拉德大小姐', 'claude大小姐', null, false],
    ['好栓', '好酸', null, false],
  ]
  for (const [term, text, score, hit] of cases) {
    it(`${term} ← ${text}`, () => {
      const h = hitOf(lexMeme('m_0200', [term]), text)
      if (!hit) {
        expect(h).toBeNull()
        return
      }
      expect(h).not.toBeNull()
      expect(h!.tier).toBe(2)
      expect(h!.phonetic_score).toBeCloseTo(score!, 3)
      expect(h!.confidence).toBeCloseTo(0.72 + 0.18 * score!, 3)
    })
  }

  it('骨架固定段谐音（槽位整槽计 1 单元）', () => {
    const m = makeMeme({
      id: 'm_0201', name: '已严肃<ent>', class: 'formula',
      matcher: matcher([pattern({ kind: 'skeleton', tokens: ['已严肃', '<ent>'] })]),
    })
    const h = hitOf(m, '已严素鉴赏')
    expect(h!.tier).toBe(2)
    expect(h!.phonetic_score).toBeCloseTo(0.975, 3)
    expect(h!.confidence).toBeCloseTo(0.72 + 0.18 * 0.975, 3)
  })

  it('单字梗不参与语音扩散（L_han ≤ 1 门槛=1）', () => {
    const m = makeMeme({
      id: 'm_0202', name: '<ent>典', class: 'formula',
      matcher: matcher([pattern({ kind: 'skeleton', tokens: ['<ent>', '典'] })]),
    })
    expect(hitOf(m, '这波电')).toBeNull() // 典 ← 电 单字谐音不得借槽位放行
    expect(hitOf(m, '这波典')).not.toBeNull()
  })

  it('字面命中（Tier 1）不受语音层影响', () => {
    const h = hitOf(lexMeme('m_0203', ['豪猫']), '豪猫')
    expect(h).not.toBeNull()
    expect(h!.tier).toBe(1)
  })
})

describe('多音字与模糊音', () => {
  it('L_han ≥ 3 才允许 pyAll 回退（统一 0.75）', () => {
    // 行 在读作 xíng 的上下文里，pyAll 含 háng
    expect(readCharSequence('行走')[0].pyAll).toContain('hang')
    expect(hitOf(lexMeme('m_0210', ['杭走']), '行走')).toBeNull() // 2 字：只比 py
    const h = hitOf(lexMeme('m_0211', ['杭走了']), '行走了') // 3 字：pyAll 兜底
    expect(h).not.toBeNull()
    expect(h!.phonetic_score).toBeCloseTo((0.75 + 1 + 1) / 3, 4)
  })

  it('模糊音三组：zh/z、ang/an、n/l 计入 0.50', () => {
    expect(fuzzyOverlap(fuzzyVariants('yan'), fuzzyVariants('yang'))).toBe(true)
    expect(fuzzyOverlap(fuzzyVariants('chuan'), fuzzyVariants('cuan'))).toBe(true)
    expect(fuzzyOverlap(fuzzyVariants('nan'), fuzzyVariants('lan'))).toBe(true)
    expect(fuzzyOverlap(fuzzyVariants('hu'), fuzzyVariants('fu'))).toBe(false) // 不含 f/h
    const h = hitOf(lexMeme('m_0212', ['伟大无需多言']), '味大无须多羊')
    expect(h!.phonetic_score).toBeCloseTo(0.8583, 4)
  })

  it('覆写目标读音：豪猫 猫→mao2 后 蚝锚 达 0.90', () => {
    const m = lexMeme('m_0213', ['豪猫'], { phonetic: { 猫: ['mao2'] } })
    const h = hitOf(m, '蚝锚')
    expect(h).not.toBeNull()
    expect(h!.phonetic_score).toBeCloseTo(0.9, 4)
    expect(compileLiteral('豪猫', { 猫: ['mao2'] }).units[1].tone).toBe(2)
  })

  it('覆写解析接受数字声调与注音符号', () => {
    expect(parseOverrideReading('mao2')).toEqual({ py: 'mao', tone: 2 })
    expect(parseOverrideReading('māo')).toEqual({ py: 'mao', tone: 1 })
    expect(parseOverrideReading('lv4')).toEqual({ py: 'lü', tone: 4 })
    expect(parseOverrideReading('mao')).toEqual({ py: 'mao', tone: null })
  })
})

describe('首字母对齐', () => {
  it('局部缩写按位 0.25；全缩写均分不足门槛', () => {
    const h = hitOf(lexMeme('m_0220', ['伟大无需多言']), '伟大无需dy')
    expect(h!.phonetic_score).toBeCloseTo(0.75, 4)
    expect(hitOf(lexMeme('m_0221', ['伟大无需多言']), '伟大wxdy')).toBeNull()
  })

  it('大小写无关', () => {
    const h = hitOf(lexMeme('m_0222', ['Claude大小姐']), 'claude大笑姐')
    expect(h).not.toBeNull()
  })
})

describe('α 三层优先级', () => {
  const m = lexMeme('m_0230', ['豪猫'])
  it('默认 0.5 命中；CLI 0 关闭一切（含词条级）', () => {
    expect(hitOf(m, '好猫')).not.toBeNull()
    expect(hitOf(m, '好猫', { cli: 0, config: 0.5 })).toBeNull()
    const strong = lexMeme('m_0231', ['豪猫'], { phonetic_strength: 1 })
    expect(hitOf(strong, '好猫', { cli: 0 })).toBeNull()
  })
  it('词条级覆盖配置默认', () => {
    const off = lexMeme('m_0232', ['豪猫'], { phonetic_strength: 0 })
    expect(hitOf(off, '好猫', { config: 0.5 })).toBeNull()
    expect(hitOf(off, '好猫', { cli: 0.5, config: 0.5 })).not.toBeNull()
  })
  it('resolveAlpha 未经合法范围裁剪后落在 [0,1]', () => {
    expect(resolveAlpha(2, 0.2, 0.9)).toBe(1)
    expect(resolveAlpha(-1, 0.2, 0.9)).toBe(0)
    expect(resolveAlpha(undefined, 0.2, 0.9)).toBe(0.2)
    expect(resolveAlpha(undefined, undefined, undefined)).toBe(0.5)
  })
})

describe('exclude_surface 与层级', () => {
  it('只否决 Tier 2，不影响字面命中', () => {
    const m = lexMeme('m_0240', ['豪猫'], { exclude_surface: ['好猫'] })
    expect(hitOf(m, '好猫')).toBeNull()
    expect(hitOf(m, '蚝猫')).not.toBeNull()
    const literal = lexMeme('m_0241', ['豪猫', '好猫'], { exclude_surface: ['好猫'] })
    expect(hitOf(literal, '好猫')!.tier).toBe(1) // 词表里字面收了"好猫" → Tier 1 不受否决
  })
})

describe('交互位语音', () => {
  it('response 侧谐音仍走 Tier 3（置信 0.80）', () => {
    const m = makeMeme({
      id: 'm_0250', name: '对答', class: 'interaction',
      matcher: matcher([pattern({
        kind: 'interaction', trigger: { lex: ['什么水平'] }, response: { lex: ['你说得对'] },
      })]),
    })
    const h = matchCompiled(new CompiledMatcher(m), '你说得兑', ['华强买瓜什么水平', '你说得兑'])
    expect(h).not.toBeNull()
    expect(h!.tier).toBe(3)
    expect(h!.confidence).toBe(0.8)
  })
})

describe('读取兼容与迁移', () => {
  it('旧扁平 interaction 字段归一化为 trigger/response', () => {    const spec = parseMatcherSpec({
      patterns: [{
        kind: 'interaction', trigger_terms: ['上句'], trigger_tokens: [],
        response_terms: ['回应'], response_tokens: [],
      }],
      constraints: {},
    })
    const p = spec.patterns[0]
    expect(p.kind === 'interaction' && p.trigger.lex).toEqual(['上句'])
    expect(p.kind === 'interaction' && p.response.lex).toEqual(['回应'])
    expect(spec.exclude_surface).toEqual([])
  })

  it('phrases 仍按字面匹配（旧库词条行为不变）', async () => {
    const { db } = { db: openDb(makeCfg().cfg) }
    saveMeme(db, makeMeme({ id: 'm_0260', name: '典', matcher: matcher([pattern({ kind: 'lex', terms: ['典'] })]) }))
    const hits = await lookup(db, '太典了', null, 0.6, noEmbed())
    expect(hits[0].tier).toBe(1)
  })
})

describe('缓存与扫描', () => {
  it('整句分析缓存有界（LRU 4096）', () => {
    clearAnalysisCache()
    expect(analysisCacheSize()).toBe(0)
    analyze('同一条文本')
    analyze('同一条文本')
    expect(analysisCacheSize()).toBe(1)
    for (let i = 0; i < ANALYSIS_LRU_MAX + 10; i++) analyze(`填充-${i}`)
    expect(analysisCacheSize()).toBeLessThanOrEqual(ANALYSIS_LRU_MAX)
    clearAnalysisCache()
  })

  it('scanTexts 上报 Tier 2 谐音变体', () => {
    const m = lexMeme('m_0270', ['豪猫'])
    const [counts, excerpts, phonetic] = scanTexts([new CompiledMatcher(m)], [['今天遇到一只蚝猫', null]])
    expect(counts.get('m_0270')).toBe(1)
    expect(excerpts.get('m_0270')!.has('蚝猫')).toBe(true)
    expect(phonetic.get('m_0270')!.has('蚝猫')).toBe(true)
  })

  it('toneStrippedKey 只接受纯汉字', () => {
    expect(toneStrippedKey('伟大无需多言')).toBe('wei da wu xu duo yan')
    expect(toneStrippedKey('伟大.dy')).toBeNull()
  })
})

describe('写路径协同', () => {
  it('backtest Phonetic Diff：留出语音命中与负例语音误报分开计数', () => {
    const db = openDb(makeCfg().cfg)
    seedComments(db, ['我家的好猫真可爱'], [1001])
    const m = lexMeme('m_0300', ['豪猫'])
    const res = runBacktest(db, m, new CompiledMatcher(m, { config: 0.5 }), ['豪猫'], {
      holdout_texts: ['蚝猫'], negatives: 200, min_hit: 0.7, max_fp: 0.02,
    })
    expect(res.hits).toBe(1)
    expect(res.phonetic_hits).toBe(1)
    expect(res.false_positives).toBe(1)
    expect(res.phonetic_false_positives).toBe(1)
    expect(res.phonetic_samples[0]).toContain('好猫')
  })

  it('--full-phonetic-scan 全库只统计 Tier 2 新增命中', () => {
    const db = openDb(makeCfg().cfg)
    seedComments(db, ['蚝猫路过', '完全无关的一句话'], [1001, 1002])
    const m = lexMeme('m_0301', ['豪猫'])
    const scan = fullScanPhonetic(db, new CompiledMatcher(m, { config: 0.5 }))
    expect(scan.scanned).toBe(2)
    expect(scan.hits).toBe(1)
  })

  it('候选同音关联：L_han ≥4 且去声调拼音一致', () => {
    const db = openDb(makeCfg().cfg)
    saveMeme(db, makeMeme({ id: 'm_0310', name: '伟大无需多言', matcher: null }))
    expect(homophoneRefs(db, '味大无需多盐')).toEqual([{ id: 'm_0310', type: 'homophone', score: 0.6 }])
    expect(homophoneRefs(db, '味大多盐')).toEqual([]) // 固定汉字数 <4
    expect(homophoneRefs(db, '伟大无需多言')).toEqual([]) // 同字面不是同音关联
  })

  it('旧扁平 interaction entry 仍可 add（curator 满分库 / 旧 entry 兼容）', async () => {
    const { cfg } = makeCfg()
    const db = openDb(cfg)
    const entry = {
      name: '对答', aliases: [], class: 'interaction', birth_circa: null,
      card: { gist: '对上句的固定回应', usage: [], taboo: null, register: null, aggression: '低' },
      examples: ['上句：你说啥 本句：对'],
      matcher: {
        patterns: [{ kind: 'interaction', trigger_terms: ['你说啥'], response_terms: ['对'] }],
        constraints: {},
      },
      lineage_parent: null, lineage_mutation: null, notes: null,
    }
    const res = await runAddEntry(db, cfg, entry, { holdout_texts: ['上句：你说啥 本句：对'] })
    expect(res.meme.matcher).not.toBeNull()
    const p = res.meme.matcher!.patterns[0]
    expect(p.kind === 'interaction' && p.trigger.lex).toEqual(['你说啥'])
  })
})

describe('matcher 校验（语音字段）', () => {
  it('phonetic 覆写长度/读音非法时报错', () => {
    const spec = (extra: Partial<MatcherSpec>) =>
      matcher([pattern({ kind: 'lex', terms: ['豪猫'] })], undefined, extra)
    expect(() => validateAndCompile(spec({ phonetic: { 猫: ['mao1', 'mao2'] } }))).toThrow(MatcherError)
    expect(() => validateAndCompile(spec({ phonetic: { 猫: [''] } }))).toThrow(MatcherError)
    expect(() => validateAndCompile(spec({ phonetic_strength: 1.2 } as never))).toThrow(MatcherError)
    expect(() => validateAndCompile(spec({ exclude_surface: [''] }))).toThrow(MatcherError)
  })

  it('interaction 两侧都空被拒', () => {
    const bad = matcher([pattern({
      kind: 'interaction', trigger: { lex: [], skel: [] }, response: { lex: ['回应'] },
    })])
    expect(() => validateAndCompile(bad)).toThrow(MatcherError)
  })
})

describe('模式编译', () => {
  it('标点不计入 L，但参与字面匹配', () => {
    const p = compileLiteral('好.猫')
    expect(p.L).toBe(2)
    expect(p.Lhan).toBe(2)
  })

  it('ASCII 字面段整段计 1 个硬锚点', () => {
    const p = compileLiteral('Claude大小姐')
    expect(p.L).toBe(4)
    expect(p.Lhan).toBe(3)
  })
})

describe('管道端到端', () => {
  it('lookup 输出 phonetic_score 且骨架字面为 Tier 1', async () => {
    const db = openDb(makeCfg().cfg)
    saveMeme(db, lexMeme('m_0280', ['豪猫']))
    saveMeme(db, makeMeme({
      id: 'm_0281', name: '一眼X鉴定为Y', class: 'formula',
      matcher: matcher([pattern({ kind: 'skeleton', tokens: ['一眼', '<ent>', '鉴定为', '<ent>'] })]),
    }))
    const hits = await lookup(db, '一眼原神鉴定为云玩家，这猫真豪猫', null, 0.6, noEmbed())
    const skeleton = hits.find((h) => h.meme_id === 'm_0281')!
    const lex = hits.find((h) => h.meme_id === 'm_0280')
    expect(skeleton.tier).toBe(1)
    expect(lex?.tier === 1 || lex === undefined).toBe(true)
  })

  it('上游预处理：validateAndCompile 填充 compiled_readings 且候选持久化 phonetic_key', () => {
    const compiled = validateAndCompile(matcher([pattern({ kind: 'lex', terms: ['豪猫'] })], undefined, {
      phonetic: { 猫: ['mao2'] },
    }))
    expect(compiled.compiled_readings).toEqual({ 豪猫: ['hao2', 'mao2'] })
    const m = makeMeme({ id: 'm_0282', name: '豪猫', matcher: compiled })
    expect(hitOf(m, '蚝锚')?.phonetic_score).toBeCloseTo(0.9, 3)

    const db = openDb(makeCfg().cfg)
    const c = upsertFromSignal(db, {
      head: '伟大无需多言', channel: 'phrase', kind_guess: 'word',
      usages: [{ text: '伟大无需多言', aid: 1, rpid: 1, root: 0, parent: 0, mid: 1, ctime: 1, chain: false }],
      video_pairs: [{ aid: 1, up_mid: 1 }],
    })
    c.phonetic_key = toneStrippedKey(c.head)
    db.prepare('UPDATE candidates SET phonetic_key=? WHERE cid=?').run(c.phonetic_key, c.cid)
    expect(getCand(db, c.cid)?.phonetic_key).toBe('wei da wu xu duo yan')
  })
})
