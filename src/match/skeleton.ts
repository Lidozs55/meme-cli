/**
 * 字面骨架/词表匹配（无语音）：供 holdout 资格判定、交互位字面配对与旧调用方复用。
 * 实际 4-Tier 匹配在 match/pipeline.ts；这里只做 exact-only 的字面判定。
 */
import { analyze } from '../phonetic/cells.ts'
import type { InteractionSide } from '../models.ts'
import { compileLiteral, compileSkeleton, scanPattern, type UnitHit } from './units.ts'

export interface SkeletonHit {
  start: number
  end: number
  matched: string
}

function toHit(text: string, hit: UnitHit | null): SkeletonHit | null {
  if (!hit) return null
  return { start: hit.start, end: hit.end, matched: text.slice(hit.start, hit.end) }
}

/** 字面命中一个骨架 token 串（exact-only）。 */
export function matchSkeletonLiteral(text: string, tokens: string[]): SkeletonHit | null {
  if (!text || !tokens.length) return null
  return toHit(text, scanPattern(analyze(text), compileSkeleton(tokens), { allowAll: false, exactOnly: true }))
}

/** 交互位单侧的字面命中（skel 优先 lex，与 compileSide 一致）。 */
export function matchSideLiteral(side: InteractionSide, text: string): SkeletonHit | null {
  if (!text) return null
  if (side.skel?.length) return matchSkeletonLiteral(text, side.skel)
  const at = analyze(text)
  for (const term of [...(side.lex ?? [])].sort((a, b) => b.length - a.length)) {
    if (!term) continue
    const hit = scanPattern(at, compileLiteral(term), { allowAll: false, exactOnly: true })
    if (hit) return toHit(text, hit)
  }
  return null
}
