/**
 * 字级单元匹配器：词条/骨架/交互位共用同一套单元对齐与加权评分。
 *
 * 单元 = 汉字单字 / ASCII 字面段 / 槽位（<num> 等硬槽，<ent>/<any> 任意槽）/ 标点。
 * 评分模型见 docs/near-sound-adaptation.md §3：
 *   字面/锚点/槽位 1.00；同音同调 0.90；同音异调 0.75；模糊近音 0.50；首字母 0.25；不匹配 0。
 * 任一位置为 0 直接否决整串。
 */
import { initialClass, type AnalyzedText, type RichCell } from '../phonetic/cells.ts'
import { fuzzyOverlap, fuzzyVariants, parseOverrideReading, readCharSequence } from '../phonetic/pinyin.ts'
import type { InteractionSide } from '../models.ts'

export type UnitKind = 'han' | 'ascii' | 'punct' | 'slot'

export interface Unit {
  kind: UnitKind
  /** 汉字为单字；ascii 为小写字面；punct 为单字符；slot 为槽位名。 */
  surface: string
  /** 模式侧目标读音（仅 han）。 */
  py?: string
  /** 目标声调；null = 覆写未给调（按同音异调计）。 */
  tone?: number | null
  fuzzy?: string[]
  initial?: string
  /** 是否计入有效单元数 L（标点不计）。 */
  counted: boolean
  /** <ent>/<any>：吞 1-3 个 jieba token。 */
  anySlot?: boolean
}

export interface CompiledPattern {
  units: Unit[]
  /** 有效单元数 L（不含标点）。 */
  L: number
  /** 固定汉字数 L_han。 */
  Lhan: number
  /** 原始模式文本（约束重叠探测用）。 */
  source: string
  /** Tier 2 起点预过滤键；null = 从任意单元起步（首单元是任意槽）。 */
  startKeys: string[] | null
}

const RE_HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/
const RE_ASCII = /^[A-Za-z0-9]+/
const SLOT_RE = /^<[a-z]+>$/

function makePattern(units: Unit[], source: string): CompiledPattern {
  let L = 0
  let Lhan = 0
  for (const u of units) {
    if (!u.counted) continue
    L += 1
    if (u.kind === 'han') Lhan += 1
  }
  const first = units[0]
  let startKeys: string[] | null = null
  if (first) {
    if (first.kind === 'han') {
      startKeys = []
      if (first.initial) startKeys.push(`h:${initialClass(first.initial)}`)
      startKeys.push(`x:${first.surface}`)
    } else if (first.kind === 'ascii') {
      startKeys = [`a:${first.surface}`, `x:${first.surface}`]
    } else if (first.kind === 'punct') {
      startKeys = [`p:${first.surface}`]
    } else if (first.kind === 'slot' && !first.anySlot) {
      startKeys = [`s:${first.surface}`]
    }
  }
  return { units, L, Lhan, source, startKeys }
}

/**
 * 模式侧逐字目标读音：默认取整段（仅汉字）的上下文首选读音，
 * `matcher.phonetic` 的片段覆写（数字声调或注音符号）按出现位置覆盖。
 * 结果按 term+覆写走有界缓存：loadMatchers 每次都会重编译，避免逐次注音。
 */
const readingsCache = new Map<string, Map<number, { py: string; tone: number | null; fuzzy: string[] }>>()
const READINGS_CACHE_MAX = 2048

function targetReadings(text: string, overrides?: Record<string, string[]>): Map<number, {
  py: string
  tone: number | null
  fuzzy: string[]
}> {
  const hasOverrides = overrides && Object.keys(overrides).length > 0
  const cacheKey = hasOverrides ? `${text}\u0000${JSON.stringify(overrides)}` : text
  const cached = readingsCache.get(cacheKey)
  if (cached) {
    readingsCache.delete(cacheKey)
    readingsCache.set(cacheKey, cached)
    return cached
  }
  const out = new Map<number, { py: string; tone: number | null; fuzzy: string[] }>()
  const hanPositions: number[] = []
  for (let i = 0; i < text.length; i++) if (RE_HAN.test(text[i])) hanPositions.push(i)
  if (hanPositions.length) {
    const readings = readCharSequence(hanPositions.map((i) => text[i]).join(''))
    hanPositions.forEach((pos, i) => {
      const r = readings[i]
      out.set(pos, {
        py: r?.py ?? '',
        tone: r?.tone ?? null,
        fuzzy: r?.fuzzy ?? [],
      })
    })
    if (overrides) {
      for (const [key, values] of Object.entries(overrides)) {
        if (!key || !Array.isArray(values) || !values.length || !text.includes(key)) continue
        const keyHan = [...key].filter((ch) => RE_HAN.test(ch)).length
        if (keyHan !== values.length) continue // 长度不匹配的覆写视为无效（entry 校验会先报错）
        let from = 0
        for (;;) {
          const at = text.indexOf(key, from)
          if (at === -1) break
          from = at + key.length
          let ordinal = 0
          for (let i = at; i < at + key.length; i++) {
            if (!RE_HAN.test(text[i])) continue
            const parsed = parseOverrideReading(values[ordinal++] ?? '')
            if (!parsed.py) continue
            out.set(i, {
              py: parsed.py,
              tone: parsed.tone,
              fuzzy: fuzzyVariants(parsed.py),
            })
          }
        }
      }
    }
  }
  readingsCache.set(cacheKey, out)
  if (readingsCache.size > READINGS_CACHE_MAX) {
    const oldest = readingsCache.keys().next().value
    if (oldest !== undefined) readingsCache.delete(oldest)
  }
  return out
}

function readingsFromPrecomputed(
  text: string, values: string[],
): Map<number, { py: string; tone: number | null; fuzzy: string[] }> | null {
  const hanPositions: number[] = []
  for (let i = 0; i < text.length; i++) if (RE_HAN.test(text[i])) hanPositions.push(i)
  if (hanPositions.length !== values.length) return null
  const out = new Map<number, { py: string; tone: number | null; fuzzy: string[] }>()
  for (let i = 0; i < hanPositions.length; i++) {
    const parsed = parseOverrideReading(values[i] ?? '')
    out.set(hanPositions[i], {
      py: parsed.py,
      tone: parsed.tone,
      fuzzy: parsed.py ? fuzzyVariants(parsed.py) : [],
    })
  }
  return out
}

/** 为编译期预计算（add/edit）：提取文本中每个汉字的目标读音串（如 ["hao2","mao1"]）。 */
export function extractTargetReadings(text: string, overrides?: Record<string, string[]>): string[] {
  const hanPositions: number[] = []
  for (let i = 0; i < text.length; i++) if (RE_HAN.test(text[i])) hanPositions.push(i)
  if (!hanPositions.length) return []
  const map = targetReadings(text, overrides)
  return hanPositions.map((pos) => {
    const r = map.get(pos)
    if (!r?.py) return ''
    return r.tone !== null && r.tone !== undefined ? `${r.py}${r.tone}` : r.py
  })
}

/** 编译字面串（词条 term 或骨架字面 token）：汉字逐字、ASCII 连续段整段、标点不计 L。 */
export function compileLiteral(
  text: string, overrides?: Record<string, string[]>, precomputed?: Record<string, string[]>,
): CompiledPattern {
  const units: Unit[] = []
  const pre = precomputed?.[text]
  const readings = (pre ? readingsFromPrecomputed(text, pre) : null) ?? targetReadings(text, overrides)
  let i = 0
  while (i < text.length) {
    const rest = text.slice(i)
    const ch = rest[0]
    if (/\s/.test(ch)) { i += 1; continue } // 空白不构成单元（Tier 1 仍走 raw.indexOf）
    if (RE_HAN.test(ch)) {
      const r = readings.get(i)
      units.push({
        kind: 'han', surface: ch, py: r?.py ?? '', tone: r?.tone ?? null,
        fuzzy: r?.fuzzy ?? [], initial: r?.py ? r.py[0] : '', counted: true,
      })
      i += 1
      continue
    }
    const ascii = RE_ASCII.exec(rest)
    if (ascii) {
      units.push({ kind: 'ascii', surface: ascii[0].toLowerCase(), counted: true })
      i += ascii[0].length
      continue
    }
    units.push({ kind: 'punct', surface: ch, counted: false })
    i += 1
  }
  return makePattern(units, text)
}

/** 编译骨架 tokens：字面 token 逐字展开，槽位 token 成槽位单元。 */
export function compileSkeleton(
  tokens: string[], overrides?: Record<string, string[]>, precomputed?: Record<string, string[]>,
): CompiledPattern {
  const units: Unit[] = []
  for (const tok of tokens) {
    if (SLOT_RE.test(tok)) {
      units.push({
        kind: 'slot', surface: tok, counted: true,
        anySlot: tok === '<ent>' || tok === '<any>',
      })
      continue
    }
    units.push(...compileLiteral(tok, overrides, precomputed).units)
  }
  return makePattern(units, tokens.join(' '))
}

export interface UnitHit {
  startCell: number
  endCell: number
  start: number
  end: number
  /** 整串得分 S = (Σ w) / L。 */
  score: number
}

interface WalkCtx {
  cells: RichCell[]
  cellToken: number[]
  allowAll: boolean
  exactOnly: boolean
}

function buildCtx(at: AnalyzedText, allowAll: boolean, exactOnly: boolean): WalkCtx {
  return { cells: at.getCells(), cellToken: at.getCellTokenMap(), allowAll, exactOnly }
}

function hanWeight(u: Unit, cell: RichCell, allowAll: boolean, exactOnly: boolean): number {
  if (cell.kind !== 'han') return 0
  if (cell.surface === u.surface) return 1
  if (exactOnly) return 0
  if (!u.py || !cell.py) return 0
  if (cell.py === u.py) {
    if (u.tone !== null && u.tone !== undefined && cell.tone === u.tone) return 0.9
    return 0.75
  }
  if (allowAll && cell.pyAll?.includes(u.py)) return 0.75
  if (fuzzyOverlap(u.fuzzy, cell.fuzzy)) return 0.5
  return 0
}

/** 从指定单元下标起做最优对齐（记忆化 DFS，返回剩余部分的最高加权分）。 */
function matchFrom(
  ctx: WalkCtx, p: CompiledPattern, startCell: number,
  memo: Map<number, { score: number; endCell: number } | null>,
): { score: number; endCell: number } | null {
  const { cells, cellToken } = ctx
  const n = cells.length

  const walk = (ui: number, ci: number): { score: number; endCell: number } | null => {
    if (ui >= p.units.length) return { score: 0, endCell: ci }
    if (ci >= n) return null
    const key = ui * (n + 1) + ci
    const cached = memo.get(key)
    if (cached !== undefined) return cached
    // 先占位防环（单元下标单调递增，实际不会成环）
    memo.set(key, null)
    const u = p.units[ui]
    const cell = cells[ci]
    let best: { score: number; endCell: number } | null = null
    const step = (cost: number, next: { score: number; endCell: number } | null): void => {
      if (!next) return
      const cand = { score: cost + next.score, endCell: next.endCell }
      if (!best || cand.score > best.score
        || (cand.score === best.score && cand.endCell > best.endCell)) best = cand
    }

    if (u.kind === 'han') {
      if (cell.kind === 'han') {
        const w = hanWeight(u, cell, ctx.allowAll, ctx.exactOnly)
        if (w > 0) step(w, walk(ui + 1, ci + 1))
      } else if (cell.kind === 'ascii' && !ctx.exactOnly) {
        // 局部首字母缩写：整个 ASCII 段按字符拆开对齐到同样长度的连续汉字段
        const chars = [...cell.surface.toLowerCase()]
        if (chars.length && ui + chars.length <= p.units.length) {
          let ok = true
          for (let j = 0; j < chars.length; j++) {
            const uu = p.units[ui + j]
            if (uu.kind !== 'han' || !uu.initial || chars[j] !== uu.initial) { ok = false; break }
          }
          if (ok) step(chars.length * 0.25, walk(ui + chars.length, ci + 1))
        }
      }
    } else if (u.kind === 'ascii') {
      if (cell.kind === 'ascii' && cell.surface.toLowerCase() === u.surface) step(1, walk(ui + 1, ci + 1))
    } else if (u.kind === 'punct') {
      if (cell.kind === 'punct' && cell.surface === u.surface) step(0, walk(ui + 1, ci + 1))
    } else if (u.kind === 'slot') {
      if (!u.anySlot) {
        if (cell.kind === 'slot' && cell.surface === u.surface) step(1, walk(ui + 1, ci + 1))
      } else {
        // 任意槽：按旧正则语义吞 1-3 个 jieba token；可起止于 token 中部（字面在
        // token 内结束后接槽，旧 `[^\x00]+(SEP[^\x00]+){0,2}` 同样允许回溯到字符级）。
        const t0 = cellToken[ci]
        if (t0 >= 0) {
          for (let endCell = ci + 1; endCell <= n; endCell++) {
            const tk = cellToken[endCell - 1]
            if (tk < 0) continue
            if (tk - t0 > 2) break
            step(1, walk(ui + 1, endCell))
          }
        }
      }
    }
    memo.set(key, best)
    return best
  }
  return walk(0, startCell)
}

function candidateStarts(at: AnalyzedText, p: CompiledPattern, exactOnly: boolean): number[] {
  if (p.startKeys === null) {
    const out: number[] = []
    for (let i = 0; i < at.getCells().length; i++) out.push(i)
    return out
  }
  const keys = exactOnly ? p.startKeys.filter((k) => !k.startsWith('h:')) : p.startKeys
  const index = at.getStartIndex(exactOnly)
  const seen = new Set<number>()
  const out: number[] = []
  for (const key of keys) {
    for (const idx of index.get(key) ?? []) {
      if (seen.has(idx)) continue
      seen.add(idx)
      out.push(idx)
    }
  }
  out.sort((a, b) => a - b)
  return out
}

/**
 * 在整段文本上扫出最高分对齐。`exactOnly` 只认字面/硬槽（Tier 1）；
 * 否则按连续语音权重（Tier 2/3）。`accept` 用于约束否决后继续找其他位置。
 */
export function scanPattern(
  at: AnalyzedText,
  p: CompiledPattern,
  opts: { allowAll: boolean; exactOnly: boolean; accept?: (hit: UnitHit) => boolean },
): UnitHit | null {
  if (!p.L) return null
  const ctx = buildCtx(at, opts.allowAll, opts.exactOnly)
  // 对齐结果只取决于 (unitIdx, cellIdx)，与起点无关：多起点共享同一份记忆表
  const memo = new Map<number, { score: number; endCell: number } | null>()
  let best: UnitHit | null = null
  for (const start of candidateStarts(at, p, opts.exactOnly)) {
    const res = matchFrom(ctx, p, start, memo)
    if (!res || res.score <= 0) continue
    const hit: UnitHit = {
      startCell: start, endCell: res.endCell,
      start: ctx.cells[start].start, end: ctx.cells[res.endCell - 1].end,
      score: res.score / p.L,
    }
    if (opts.accept && !opts.accept(hit)) continue
    if (!best || hit.score > best.score
      || (hit.score === best.score && hit.start < best.start)) best = hit
  }
  return best
}

/** 门槛 θ(L, α)：L_han ≤ 1 强制 tol = 0（单字梗防线）。 */
export function phoneticThreshold(L: number, Lhan: number, alpha: number): number {
  if (Lhan <= 1) return 1
  const tol = 0.70 * (1 - Math.exp(-0.55 * (L - 1)))
  return 1 - alpha * tol
}

/** 交互位单侧：有 skel 时 skel 优先（沿旧 matchTokensTerms 语义），否则逐条 lex。 */
export function compileSide(
  side: InteractionSide, overrides?: Record<string, string[]>, precomputed?: Record<string, string[]>,
): CompiledPattern[] {
  if (side.skel?.length) return [compileSkeleton(side.skel, overrides, precomputed)]
  if (side.lex?.length) return side.lex.map((term) => compileLiteral(term, overrides, precomputed))
  return []
}
