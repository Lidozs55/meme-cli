/**
 * 跨语种空耳关联（Phase 5 写路径）：只给观察提示，不自动并入 aliases、不进实时匹配。
 * 支持纯英文 ↔ 纯汉字，以及中英混排（如 `Claude大小姐` ↔ `克劳德大小姐`）。
 */
import type { DatabaseSync } from 'node:sqlite'
import { allMemes } from '../entries.ts'
import type { RelatedRef } from '../models.ts'
import { TRANSLIT_MIN_SCORE, transliterationScore } from '../phonetic/translit.ts'

const LATIN = /[A-Za-z]/
const HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/

function round3(x: number): number {
  return Math.round(x * 1000) / 1000
}

/** `surf` 候选关联：候选头与既有词条名/别名互为音译（含混排）时挂 transliteration 提示。 */
export async function transliterationRefs(
  db: DatabaseSync, head: string, existing: Array<{ id: string }> = [],
): Promise<RelatedRef[]> {
  const hasLatin = LATIN.test(head)
  const hasHan = HAN.test(head)
  if (!hasLatin && !hasHan) return []
  const seen = new Set(existing.map((r) => r.id))
  const out: RelatedRef[] = []
  for (const m of allMemes(db)) {
    if (m.state === 'tombstone' || seen.has(m.id)) continue
    let best = 0
    for (const t of [m.name, ...m.aliases]) {
      const termHasLatin = LATIN.test(t)
      // 须一侧含拉丁、一侧纯汉字（同为纯汉字由 homophoneRefs 处理）
      if (hasLatin === termHasLatin) continue
      const s = await transliterationScore(head, t)
      if (s !== null && s > best) best = s
    }
    if (best >= TRANSLIT_MIN_SCORE) {
      out.push({ id: m.id, type: 'transliteration', score: round3(best) })
      seen.add(m.id)
    }
  }
  return out.sort((a, b) => b.score - a.score).slice(0, 3)
}

export interface TransliterationSuggestion {
  id: string
  name: string
  score: number
}

/** `induct` 别名建议：新词条与库内既有词条互为音译时提示（不改 entry schema）。 */
export async function transliterationSuggestions(
  db: DatabaseSync, meme: { id: string; name: string; aliases: string[] }, limit = 3,
): Promise<TransliterationSuggestion[]> {
  const terms = [meme.name, ...meme.aliases]
  const out: TransliterationSuggestion[] = []
  for (const m of allMemes(db)) {
    if (m.id === meme.id || m.state === 'tombstone') continue
    let best = 0
    for (const t of terms) {
      for (const other of [m.name, ...m.aliases]) {
        const s = await transliterationScore(t, other)
        if (s !== null && s > best) best = s
      }
    }
    if (best >= TRANSLIT_MIN_SCORE) out.push({ id: m.id, name: m.name, score: round3(best) })
  }
  return out.sort((a, b) => b.score - a.score).slice(0, limit)
}
