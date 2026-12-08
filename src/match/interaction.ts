/**
 * 交互层（③）：trigger→response 配对，检查会话位置（interaction 类）。
 * 单侧内部复用 CellMatcher（字面 + 连续语音）。
 */
import { analyze } from '../phonetic/cells.ts'
import type { PatternSpec } from '../models.ts'
import {
  compileSide, phoneticThreshold, scanPattern, type CompiledPattern, type UnitHit,
} from './units.ts'

export interface InteractionHit { start: number; end: number; matched: string }

export interface CompiledInteraction {
  trigger: CompiledPattern[]
  response: CompiledPattern[]
}

export function compileInteraction(
  pat: PatternSpec, overrides?: Record<string, string[]>, precomputed?: Record<string, string[]>,
): CompiledInteraction {
  if (pat.kind !== 'interaction') return { trigger: [], response: [] }
  return {
    trigger: compileSide(pat.trigger, overrides, precomputed),
    response: compileSide(pat.response, overrides, precomputed),
  }
}

/** 单侧字面或语音命中（字面优先；语音按 α 门槛）。 */
export function matchSide(
  text: string, pats: CompiledPattern[], alpha: number,
): { hit: UnitHit; exact: boolean } | null {
  if (!text || !pats.length) return null
  const at = analyze(text)
  for (const p of pats) {
    const hit = scanPattern(at, p, { allowAll: false, exactOnly: true })
    if (hit) return { hit, exact: true }
  }
  if (alpha <= 0) return null
  let best: { hit: UnitHit; exact: boolean } | null = null
  for (const p of pats) {
    const hit = scanPattern(at, p, { allowAll: p.Lhan >= 3, exactOnly: false })
    if (!hit || hit.score >= 1) continue
    if (hit.score < phoneticThreshold(p.L, p.Lhan, alpha)) continue
    if (!best || hit.score > best.hit.score) best = { hit, exact: false }
  }
  return best
}

/**
 * lines 为按时间序的会话文本（最后一行是待匹配行）。
 * 命中条件：最后一行匹配 response，且其前 ≤2 行内出现 trigger。
 * 返回最后一行上的 response span。
 */
export function matchInteraction(
  lines: string[], pat: CompiledInteraction, alpha: number,
): InteractionHit | null {
  if (!lines.length) return null
  const last = lines[lines.length - 1]
  const resp = matchSide(last, pat.response, alpha)
  if (!resp) return null
  for (const prev of lines.slice(-3, -1)) {
    if (matchSide(prev, pat.trigger, alpha)) {
      return { start: resp.hit.start, end: resp.hit.end, matched: last.slice(resp.hit.start, resp.hit.end) }
    }
  }
  return null
}
