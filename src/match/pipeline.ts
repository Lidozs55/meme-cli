/**
 * 匹配流水线（4-Tier）：
 *   ① 字面精确（lex 走 raw.indexOf 快路径 / skeleton 走 CellMatcher S=1.0）
 *   ② 连续语音（同一 CellMatcher，θ ≤ S < 1.0，置信 0.72+0.18S）
 *   ③ 交互位（trigger→response，单侧复用 CellMatcher）
 *   ④ 向量兜底（≤0.70）
 * 全本地执行；α 由 `--phonetic` > matcher.phonetic_strength > config.phonetic_strength 解析。
 */
import type { DatabaseSync } from 'node:sqlite'
import { kvGet, PHONETIC_ENGINE, type Row } from '../db.ts'
import { allMemes, get as getMeme } from '../entries.ts'
import type { Constraints, Meme } from '../models.ts'
import { analyze, type AnalyzedText } from '../phonetic/cells.ts'
import { checkConstraints, findTerms } from './lexicon.ts'
import { compileInteraction, matchInteraction, type CompiledInteraction } from './interaction.ts'
import {
  compileLiteral, compileSkeleton, phoneticThreshold, scanPattern,
  type CompiledPattern, type UnitHit,
} from './units.ts'
import { blobToVec, cosine, getEmbedder, type Embedder } from './vector.ts'

export const DEFAULT_PHONETIC_STRENGTH = 0.5

/** α 解析：CLI 运行时 > 词条级 > 全局配置（默认 0.5）。`--phonetic 0` 全局关闭。 */
export function resolveAlpha(
  cli: number | undefined, entry: number | undefined, config: number | undefined,
): number {
  const a = cli ?? entry ?? config ?? DEFAULT_PHONETIC_STRENGTH
  return Math.min(1, Math.max(0, a))
}

export interface PhoneticOptions {
  /** CLI --phonetic（最高优先级；0 = 全局关闭）。 */
  cli?: number
  /** config.json phonetic_strength。 */
  config?: number
  /** 是否使用库内预计算的 compiled_readings（引擎不一致时为 false）。 */
  useCompiledReadings?: boolean
}

export interface MatchHit {
  meme_id: string
  name: string
  class: string
  start: number
  end: number
  excerpt: string
  tier: number // 1 字面 | 2 语音 | 3 交互 | 4 向量
  confidence: number
  method: string
  /** Tier 2 的连续语音得分 S。 */
  phonetic_score?: number
}

interface LexSet { terms: string[]; compiled: CompiledPattern[] }

export class CompiledMatcher {
  readonly meme: Meme
  readonly constraints: Constraints | null
  readonly alpha: number
  readonly excludeSurface: string[]
  readonly lexSets: LexSet[] = []
  readonly skeletons: CompiledPattern[] = []
  readonly interactions: CompiledInteraction[] = []

  constructor(meme: Meme, opts: PhoneticOptions = {}) {
    this.meme = meme
    const spec = meme.matcher
    this.constraints = spec ? spec.constraints : null
    this.excludeSurface = spec?.exclude_surface ?? []
    this.alpha = resolveAlpha(opts.cli, spec?.phonetic_strength, opts.config)
    if (!spec) return
    const precomputed = opts.useCompiledReadings === false ? undefined : spec.compiled_readings
    for (const p of spec.patterns) {
      if (p.kind === 'lex') {
        const terms = p.terms.filter((t) => t && t.trim())
        this.lexSets.push({
          terms,
          compiled: terms.map((t) => compileLiteral(t, spec.phonetic, precomputed)),
        })
      } else if (p.kind === 'skeleton') {
        this.skeletons.push(compileSkeleton(p.tokens, spec.phonetic, precomputed))
      } else {
        this.interactions.push(compileInteraction(p, spec.phonetic, precomputed))
      }
    }
  }

  /** 词表字面（向量回声称谓直接包含目标词的否决集用）。 */
  allLexTerms(): string[] {
    return this.lexSets.flatMap((s) => s.terms)
  }
}

const warnedMismatch = new WeakSet<DatabaseSync>()

export function loadMatchers(db: DatabaseSync, phonetic: PhoneticOptions = {}): CompiledMatcher[] {
  const dbEngine = kvGet(db, 'phonetic_engine')
  const mismatch = dbEngine !== null && dbEngine !== PHONETIC_ENGINE
  if (mismatch && !warnedMismatch.has(db)) {
    warnedMismatch.add(db)
    console.error(`[meme] 库内读音引擎为 ${dbEngine}（当前 ${PHONETIC_ENGINE}），已忽略预计算读音并回退运行时计算；可执行 rebuildPhoneticCache 重建。`)
  }
  const opts: PhoneticOptions = mismatch ? { ...phonetic, useCompiledReadings: false } : phonetic
  return allMemes(db).filter((m) => m.matcher !== null).map((m) => new CompiledMatcher(m, opts))
}

const emptyConstraints = (): Constraints => ({
  standalone: false, sentence_final: false, forbid_inner: false,
  forbid_context: [], require_context: [], context_window: 12,
})

/** 骨架/交互层的 span 覆盖多 token：只做 context 约束（forbid_inner/位置约束是词法语义）。 */
function checkContextConstraints(text: string, start: number, end: number, cons: Constraints): boolean {
  if (!cons.forbid_context.length && !cons.require_context.length) return true
  return checkConstraints(text, start, end, cons, undefined, text.slice(start, end))
}

function surfaceOf(text: string, hit: { start: number; end: number }): string {
  return text.slice(hit.start, hit.end)
}

function excluded(cm: CompiledMatcher, text: string, hit: { start: number; end: number }): boolean {
  if (!cm.excludeSurface.length) return false
  const surface = surfaceOf(text, hit)
  const lower = surface.toLowerCase()
  return cm.excludeSurface.some((s) => s && (s === surface || s.toLowerCase() === lower))
}

interface Candidate {
  tier: 1 | 2 | 3
  confidence: number
  method: string
  start: number
  end: number
  excerpt: string
  score: number
  phonetic?: number
}

function better(a: Candidate, b: Candidate | null): boolean {
  if (!b) return true
  if (a.tier !== b.tier) return a.tier < b.tier
  if (a.confidence !== b.confidence) return a.confidence > b.confidence
  const la = a.end - a.start
  const lb = b.end - b.start
  if (la !== lb) return la > lb
  return a.start < b.start
}

function phonConf(score: number): number {
  return 0.72 + 0.18 * score
}

/** 对单个词条跑 ①②③，返回最高层命中。 */
export function matchCompiled(cm: CompiledMatcher, text: string, ctxLines: string[] | null): MatchHit | null {
  const cons = cm.constraints ?? emptyConstraints()
  const at: AnalyzedText = analyze(text)
  const cands: Candidate[] = []
  const offer = (c: Candidate): void => { cands.push(c) }

  // ① 字面：lex（raw.indexOf 快路径；跨 lex patterns 合并后长词优先，沿旧行为）
  const spans = cons.forbid_inner ? at.getWordSpans() : undefined
  const allLexTerms = cm.allLexTerms()
  if (allLexTerms.length) {
    const hit = findTerms(text, allLexTerms, cons, spans)
    if (hit) {
      offer({
        tier: 1, confidence: 0.95, method: 'lexicon',
        start: hit.start, end: hit.end, excerpt: hit.term, score: 1,
      })
    }
  }
  // ① 字面：skeleton（CellMatcher S=1.0）
  for (const p of cm.skeletons) {
    const hit = scanPattern(at, p, { allowAll: false, exactOnly: true })
    if (!hit || !checkContextConstraints(text, hit.start, hit.end, cons)) continue
    offer({
      tier: 1, confidence: 0.90, method: 'skeleton',
      start: hit.start, end: hit.end, excerpt: surfaceOf(text, hit), score: 1,
    })
  }

  // ② 连续语音（已有 Tier 1 命中时不可能反超，跳过省算力）
  if (cm.alpha > 0 && !cands.length) {
    for (const set of cm.lexSets) {
      for (const p of set.compiled) {
        const accept = (h: UnitHit): boolean => {
          if (excluded(cm, text, h)) return false
          return checkConstraints(text, h.start, h.end, cons, at.getWordSpans(), p.source)
        }
        const hit = scanPattern(at, p, { allowAll: p.Lhan >= 3, exactOnly: false, accept })
        if (!hit) continue
        if (hit.score >= 1 - 1e-9) {
          // 字面等价（大小写/空白差异）仍按字面命中计
          offer({
            tier: 1, confidence: 0.95, method: 'lexicon',
            start: hit.start, end: hit.end, excerpt: surfaceOf(text, hit), score: 1,
          })
          continue
        }
        if (hit.score < phoneticThreshold(p.L, p.Lhan, cm.alpha)) continue
        offer({
          tier: 2, confidence: phonConf(hit.score), method: 'phonetic',
          start: hit.start, end: hit.end, excerpt: surfaceOf(text, hit), score: hit.score,
          phonetic: hit.score,
        })
      }
    }
    for (const p of cm.skeletons) {
      const accept = (h: UnitHit): boolean =>
        !excluded(cm, text, h) && checkContextConstraints(text, h.start, h.end, cons)
      const hit = scanPattern(at, p, { allowAll: p.Lhan >= 3, exactOnly: false, accept })
      if (!hit || hit.score >= 1 - 1e-9) continue
      if (hit.score < phoneticThreshold(p.L, p.Lhan, cm.alpha)) continue
      offer({
        tier: 2, confidence: phonConf(hit.score), method: 'phonetic',
        start: hit.start, end: hit.end, excerpt: surfaceOf(text, hit), score: hit.score,
        phonetic: hit.score,
      })
    }
  }

  // ③ 交互位
  if (cm.interactions.length && ctxLines && !cands.length) {
    for (const pat of cm.interactions) {
      const hit = matchInteraction(ctxLines, pat, cm.alpha)
      if (!hit || !checkContextConstraints(text, hit.start, hit.end, cons)) continue
      offer({
        tier: 3, confidence: 0.80, method: 'interaction',
        start: hit.start, end: hit.end, excerpt: hit.matched, score: 0,
      })
    }
  }

  if (!cands.length) return null
  let best = cands[0]
  for (const c of cands.slice(1)) if (better(c, best)) best = c
  const hit: MatchHit = {
    meme_id: cm.meme.id,
    name: cm.meme.name,
    class: cm.meme.class,
    start: best.start,
    end: best.end,
    excerpt: best.excerpt,
    tier: best.tier,
    confidence: best.confidence,
    method: best.method,
  }
  if (best.phonetic !== undefined) hit.phonetic_score = best.phonetic
  return hit
}

/** 重叠 span 去重：按 tier 升序处理，先到先得（高 tier 必然先入 kept）。 */
function dedup(hits: MatchHit[]): MatchHit[] {
  hits.sort((a, b) => a.tier - b.tier || b.end - b.start - (a.end - a.start) || (a.meme_id < b.meme_id ? -1 : 1))
  const kept: MatchHit[] = []
  for (const h of hits) {
    if (kept.some((k) => h.start < k.end && k.start < h.end)) continue
    kept.push(h)
  }
  kept.sort((a, b) => a.start - b.start || (a.meme_id < b.meme_id ? -1 : 1))
  return kept
}

/** read path 主入口：识别一段文本里的梗（命中 span + 置信度）。 */
export async function lookup(
  db: DatabaseSync,
  text: string,
  ctxLines: string[] | null = null,
  vectorThreshold = 0.6,
  embedder: Embedder | null = null,
  maxVectorHits = 3,
  phonetic: PhoneticOptions = {},
): Promise<MatchHit[]> {
  const matchers = loadMatchers(db, phonetic)
  const hits: MatchHit[] = []
  // 约束否决集：词条含目标词但被位置/语境约束否决（"为什么不回答我？"）——
  // 向量层不得再为它报低置信回声（实战反馈的"回声残留"）
  const vetoed = new Set<string>()
  for (const cm of matchers) {
    const h = matchCompiled(cm, text, ctxLines)
    if (h) hits.push(h)
    else if (cm.allLexTerms().some((t) => t && text.includes(t))) vetoed.add(cm.meme.id)
  }
  const deduped = dedup(hits)
  // ④ 向量兜底：整段文本做例句近邻（捕获未见变体；span 恒为全文，置信 ≤0.7）
  const emb = embedder ?? getEmbedder()
  if (emb.available) {
    const near = await vectorNearest(db, text, emb, maxVectorHits)
    for (const [memeId, score] of near) {
      if (score < vectorThreshold) continue
      if (deduped.some((h) => h.meme_id === memeId) || vetoed.has(memeId)) continue
      const m = getMeme(db, memeId)
      if (!m) continue
      deduped.push({
        meme_id: memeId, name: m.name, class: m.class,
        start: 0, end: text.length, excerpt: text.slice(0, 40),
        tier: 4, confidence: Math.min(score, 0.7), method: 'vector',
      })
    }
    deduped.sort((a, b) => a.tier - b.tier || b.confidence - a.confidence || (a.meme_id < b.meme_id ? -1 : 1))
  }
  return deduped
}

/** 查询向量 vs 全体例句向量（例句级），每词条取最佳例句。 */
export async function vectorNearest(
  db: DatabaseSync, text: string, embedder: Embedder, topk = 5,
): Promise<Array<[string, number]>> {
  const rows = db.prepare('SELECT meme_id, idx, dim, vec FROM meme_vectors ORDER BY meme_id, idx').all() as Row[]
  if (!rows.length) return []
  const q = await embedder.embed([text])
  if (!q || !q.length) return []
  const query = q[0]
  const best = new Map<string, number>()
  let dimMismatch = false
  for (const r of rows) {
    const dim = r.dim as number
    if (dim !== query.length) { // 库内残留异维度向量（更换 embed 模型后未重建）→ 优雅降级
      dimMismatch = true
      break
    }
    const s = cosine(blobToVec(r.vec as Uint8Array), query)
    const mid = r.meme_id as string
    if (s > (best.get(mid) ?? -1)) best.set(mid, s)
  }
  if (dimMismatch) {
    console.error('meme: 向量库维度不一致（曾更换 embed 模型？），本次跳过向量兜底')
    return []
  }
  return [...best.entries()].sort((a, b) => b[1] - a[1]).slice(0, topk)
}

/**
 * 批量野外复查（surf 用）：①②③层。texts 为 (文本, 会话上下文|null) 对。
 * 第三个返回值为 Tier 2 语音命中的字面摘录（供 surf 上报"谐音变体"，不写 aliases）。
 */
export function scanTexts(
  matchers: CompiledMatcher[], texts: Array<[string, string[] | null]>,
): [Map<string, number>, Map<string, Set<string>>, Map<string, Set<string>>] {
  const counts = new Map<string, number>()
  const excerpts = new Map<string, Set<string>>()
  const phoneticExcerpts = new Map<string, Set<string>>()
  for (const [t, ctx] of texts) {
    for (const cm of matchers) {
      const h = matchCompiled(cm, t, ctx)
      if (!h) continue
      counts.set(cm.meme.id, (counts.get(cm.meme.id) ?? 0) + 1)
      if (!excerpts.has(cm.meme.id)) excerpts.set(cm.meme.id, new Set())
      excerpts.get(cm.meme.id)!.add(h.excerpt)
      if (h.tier === 2) {
        if (!phoneticExcerpts.has(cm.meme.id)) phoneticExcerpts.set(cm.meme.id, new Set())
        phoneticExcerpts.get(cm.meme.id)!.add(h.excerpt)
      }
    }
  }
  return [counts, excerpts, phoneticExcerpts]
}
