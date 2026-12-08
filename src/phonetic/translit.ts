/**
 * 跨语种空耳相似度（Phase 5 写路径）：统一混排片段流（英文词音节串 + 汉字拼音音节），
 * 对齐“英文词 ↔ 1–3 汉字音节”与“汉字 ↔ 1 汉字”。
 *
 * 只在 `surf` 候选关联与 `induct` 别名建议里使用，不参与实时匹配。
 */
import {
  englishWordsSyllables, isKnownWord, parsePinyinSyllable, spellSyllable, type Syllable,
} from './arpabet.ts'
import { readCharSequence } from './pinyin.ts'

export type { Syllable }

/** 候选关联门槛：命中分数 ≥ 该值才挂 transliteration 提示（标定见 §7）。 */
export const TRANSLIT_MIN_SCORE = 0.66

export type ScriptSegment =
  | { kind: 'han'; surface: string; syl: Syllable }
  | { kind: 'en'; text: string; syls: Syllable[] }

const HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/
const LATIN_WORD = /[A-Za-z]+(?:['’][A-Za-z]+)?/g

const ONSET_CLASS: Record<string, string> = {
  b: 'lab', p: 'lab', m: 'lab', f: 'lab', w: 'lab',
  d: 'alv', t: 'alv',
  s: 'sib', sh: 'sib', z: 'sib', zh: 'sib', c: 'sib', ch: 'sib',
  n: 'nasal', l: 'nasal',
  j: 'pal', q: 'pal', x: 'pal', y: 'pal',
  g: 'vel', k: 'vel', h: 'vel',
}

const NUCLEUS_FAMILY: Record<string, string> = {
  a: 'a', ai: 'a', ao: 'a', an: 'a', ang: 'a',
  e: 'e', ei: 'e', en: 'e', eng: 'e', er: 'e',
  i: 'i', ia: 'i', ie: 'i', iao: 'i', iu: 'i', ian: 'i', iang: 'i', in: 'i', ing: 'i', iong: 'i',
  o: 'o', ou: 'o', ong: 'o',
  u: 'u', ua: 'u', uo: 'u', ui: 'u', uan: 'u', uang: 'u', un: 'u',
  ü: 'ü', ue: 'ü', üe: 'ü', üan: 'ü', ün: 'ü',
}

const NUCLEUS_COST: Record<string, number> = {
  'a-e': 0.35, 'a-o': 0.5, 'a-i': 0.55, 'a-u': 0.6, 'a-ü': 0.6,
  'e-o': 0.3, 'e-i': 0.45, 'e-u': 0.55, 'e-ü': 0.5,
  'i-u': 0.5, 'i-ü': 0.25,
  'u-o': 0.35, 'u-ü': 0.4, 'o-ü': 0.6,
}

function pairCost(a: string, b: string, table: Record<string, number>, fallback: number): number {
  if (a === b) return 0
  return table[`${a}-${b}`] ?? table[`${b}-${a}`] ?? fallback
}

function onsetCost(a: string, b: string): number {
  if (!a && !b) return 0
  if (!a || !b) return 0.35
  if (a === b) return 0
  const ca = ONSET_CLASS[a]
  const cb = ONSET_CLASS[b]
  return ca && ca === cb ? 0.2 : 0.9
}

function nucleusCost(a: string, b: string): number {
  if (a === b) return 0
  const fa = NUCLEUS_FAMILY[a] ?? a
  const fb = NUCLEUS_FAMILY[b] ?? b
  if (fa === fb) return 0.2
  return pairCost(fa, fb, NUCLEUS_COST, 0.8)
}

function codaCost(a: string, b: string): number {
  if (a === b) return 0
  const nasal = (c: string) => c === 'n' || c === 'ng' || c === 'm'
  if (nasal(a) && nasal(b)) return 0.15
  if (!a || !b) return 0.3
  return 0.5
}

/** 音节替换代价（0=完全一致，接近 1=基本无关）。 */
export function syllableCost(a: Syllable, b: Syllable): number {
  return Math.min(0.95, onsetCost(a.onset, b.onset) + nucleusCost(a.nucleus, b.nucleus) + codaCost(a.coda, b.coda))
}

/** 音节序列加权编辑距离（插入/删除 1，替换按音节代价）。 */
export function sequenceDistance(a: Syllable[], b: Syllable[]): number {
  const dp: number[][] = Array.from({ length: a.length + 1 }, () => Array(b.length + 1).fill(0))
  for (let i = 0; i <= a.length; i++) dp[i][0] = i
  for (let j = 0; j <= b.length; j++) dp[0][j] = j
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      dp[i][j] = Math.min(
        dp[i - 1][j] + 1,
        dp[i][j - 1] + 1,
        dp[i - 1][j - 1] + syllableCost(a[i - 1], b[j - 1]),
      )
    }
  }
  return dp[a.length][b.length]
}

const hanCache = new Map<string, Syllable[] | null>()
const HAN_CACHE_MAX = 2048

/** 中文（纯汉字）→ 逐字拼音音节；含非汉字或无声字读音时返回 null。 */
export function hanSyllables(text: string): Syllable[] | null {
  const cached = hanCache.get(text)
  if (cached !== undefined) return cached
  let result: Syllable[] | null = null
  if (text && [...text].every((ch) => HAN.test(ch))) {
    const readings = readCharSequence(text)
    if (readings.length === [...text].length && readings.every((r) => r.py)) {
      result = readings.map((r) => parsePinyinSyllable(r.py))
    }
  }
  hanCache.set(text, result)
  if (hanCache.size > HAN_CACHE_MAX) {
    const oldest = hanCache.keys().next().value
    if (oldest !== undefined) hanCache.delete(oldest)
  }
  return result
}

const enCache = new Map<string, Syllable[][]>()
const EN_CACHE_MAX = 2048

async function englishSyllables(text: string): Promise<Syllable[][]> {
  const cached = enCache.get(text)
  if (cached) return cached
  const out = await englishWordsSyllables(text)
  enCache.set(text, out)
  if (enCache.size > EN_CACHE_MAX) {
    const oldest = enCache.keys().next().value
    if (oldest !== undefined) enCache.delete(oldest)
  }
  return out
}

/**
 * 专名信号：普通英文词（play/from）与全大写缩写（UI/RSI）不作空耳候选，
 * 否则真实库里短词会反复误提示（16 万对实测 0.11%，但集中在这些词上）。
 */
async function looksLikeName(text: string): Promise<boolean> {
  const words = text.match(/[A-Za-z]+/g) ?? []
  const first = words[0] ?? ''
  if (!first) return false
  if (!/[aeiouy]/i.test(text)) return false // 无元音字母：缩写（js/gpt/hhh）
  if (words.length === 1 && first.length <= 3) return false // Pro/UI/RSI 类短串
  if (/[0-9@]/.test(text)) return true
  if (words.length >= 2) return true
  const allCaps = /^[A-Z0-9\s.@\-_]+$/.test(text)
  if (allCaps && first.length <= 4) return false // UI/RSI/NPC 类缩写
  if (/[A-Z]/.test(text)) return true // Claude/iPhone/Mujica
  return !(await isKnownWord(first)) // 小写词典词视为普通词汇
}

const segCache = new Map<string, ScriptSegment[] | null>()
const SEG_CACHE_MAX = 2048

/**
 * 将任意中英混排或单语文本切分为统一片段流（英文词音节串 + 汉字音节）。
 * 整句汉字一起送入 pinyin-pro 保留上下文消歧；空白与常见连接标点跳过。
 */
export async function parseSegments(text: string): Promise<ScriptSegment[] | null> {
  const cached = segCache.get(text)
  if (cached !== undefined) return cached
  const hanChars: string[] = []
  const tokens: Array<{ kind: 'han'; idx: number; surface: string } | { kind: 'en'; text: string }> = []
  let i = 0
  let ok = true
  while (i < text.length) {
    const ch = text[i]
    if (/[\s0-9.'’@\-_]/.test(ch)) { i += 1; continue }
    if (HAN.test(ch)) {
      tokens.push({ kind: 'han', idx: hanChars.length, surface: ch })
      hanChars.push(ch)
      i += 1
      continue
    }
    LATIN_WORD.lastIndex = i
    const m = LATIN_WORD.exec(text)
    if (m && m.index === i) {
      tokens.push({ kind: 'en', text: m[0] })
      i += m[0].length
      continue
    }
    ok = false
    break
  }
  let out: ScriptSegment[] | null = null
  if (ok && tokens.length) {
    const hanSyls = hanChars.length ? hanSyllables(hanChars.join('')) : []
    if (!hanChars.length || hanSyls) {
      out = []
      for (const tok of tokens) {
        if (tok.kind === 'han') {
          out.push({ kind: 'han', surface: tok.surface, syl: hanSyls![tok.idx] })
        } else {
          const syls = (await englishSyllables(tok.text))[0]
          if (!syls?.length) { out = null; break }
          out.push({ kind: 'en', text: tok.text, syls })
        }
      }
    }
  }
  segCache.set(text, out)
  if (segCache.size > SEG_CACHE_MAX) {
    const oldest = segCache.keys().next().value
    if (oldest !== undefined) segCache.delete(oldest)
  }
  return out
}

/** 候选用统一近似拼音键（空格分隔音节，如 `Claude大小姐` → `ke lao de da xiao jie`）。 */
export async function phrasePhoneticKey(text: string): Promise<string | null> {
  const segs = await parseSegments(text)
  if (!segs?.length) return null
  const parts: string[] = []
  for (const s of segs) {
    if (s.kind === 'han') parts.push(spellSyllable(s.syl.onset, s.syl.nucleus, s.syl.coda))
    else for (const syl of s.syls) parts.push(spellSyllable(syl.onset, syl.nucleus, syl.coda))
  }
  return parts.join(' ')
}

/** 英文音节序列与中文音节序列的对齐距离（1 词 ↔ 1–3 汉字音节）；不可比时 null。 */
export function alignmentDistance(words: Syllable[][], han: Syllable[]): number | null {
  const enSegs: ScriptSegment[] = words.map((syls, i) => ({ kind: 'en', text: `w${i}`, syls }))
  const hanSegs: Array<Extract<ScriptSegment, { kind: 'han' }>> = han.map((syl) => ({ kind: 'han', surface: '', syl }))
  return segmentAlignmentDistance(enSegs, hanSegs)
}

/** 混排/英文片段序列与纯汉字音节序列对齐：en ↔ 1–3 汉字音节，han ↔ 1 汉字音节。 */
export function segmentAlignmentDistance(
  enSide: ScriptSegment[],
  hanSide: Array<Extract<ScriptSegment, { kind: 'han' }>>,
): number | null {
  const n = enSide.length
  const m = hanSide.length
  if (!n || m < n) return null
  let prev: number[] = Array(m + 1).fill(Number.POSITIVE_INFINITY)
  prev[0] = 0
  for (let i = 0; i < n; i++) {
    const seg = enSide[i]
    const cur: number[] = Array(m + 1).fill(Number.POSITIVE_INFINITY)
    for (let j = 0; j <= m; j++) {
      if (!Number.isFinite(prev[j])) continue
      if (seg.kind === 'han') {
        if (j + 1 > m) continue
        const target = hanSide[j]
        const cost = seg.surface && seg.surface === target.surface
          ? 0
          : syllableCost(seg.syl, target.syl)
        cur[j + 1] = Math.min(cur[j + 1], prev[j] + cost)
      } else {
        for (let k = 1; k <= 3; k++) {
          if (j + k > m) break
          const slice = hanSide.slice(j, j + k).map((h) => h.syl)
          const dist = sequenceDistance(seg.syls, slice) / Math.max(seg.syls.length, k)
          cur[j + k] = Math.min(cur[j + k], prev[j] + dist)
        }
      }
    }
    prev = cur
  }
  const total = prev[m]
  if (!Number.isFinite(total)) return null
  return total / n
}

async function allLatinRunsLookLikeNames(text: string): Promise<boolean> {
  const runs = text.match(/[A-Za-z0-9'’\s.@\-_]+/g) ?? []
  const latinRuns = runs.map((r) => r.trim()).filter((r) => /[A-Za-z]/.test(r))
  if (!latinRuns.length) return false
  for (const run of latinRuns) {
    if (!(await looksLikeName(run))) return false
  }
  return true
}

/**
 * 英文/中英混排 ↔ 中文音译相似度（0–1，越大越像）；不可比返回 null。
 * 要求一侧含至少 1 个英文片段、另一侧为纯汉字且 ≥2 音节（单字梗与纯汉字同音不走此路）。
 */
export async function transliterationScore(a: string, b: string): Promise<number | null> {
  const segA = await parseSegments(a)
  const segB = await parseSegments(b)
  if (!segA?.length || !segB?.length) return null
  const aHasEn = segA.some((s) => s.kind === 'en')
  const bHasEn = segB.some((s) => s.kind === 'en')
  if (aHasEn === bHasEn) return null // 须一侧含英文、一侧纯汉字
  const enSide = aHasEn ? segA : segB
  const enRaw = aHasEn ? a : b
  const hanSide = (aHasEn ? segB : segA) as Array<Extract<ScriptSegment, { kind: 'han' }>>
  if (hanSide.length < 2) return null
  if (!(await allLatinRunsLookLikeNames(enRaw))) return null
  const dist = segmentAlignmentDistance(enSide, hanSide)
  if (dist === null) return null
  return Math.max(0, Math.min(1, 1 - dist))
}

/** 测试/长驻进程用：清空音节缓存。 */
export function clearTranslitCaches(): void {
  hanCache.clear()
  enCache.clear()
  segCache.clear()
}
