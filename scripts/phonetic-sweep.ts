/**
 * 语音层标定：α 曲线（Phonetic Diff）。
 *
 *   1. 在 benchmarks/phonetic-v1/cases.jsonl 上验证 phonetic / homophone-neg 切片；
 *   2. 在真实库随机负例上统计 Tier 2 误报率（`--phonetic 0` 为基线，逐 α 对比）；
 *   3. 输出 α → {切片准确率, 负例语音误报率} 曲线，供默认参数标定。
 *
 * 用法：
 *   npx tsx scripts/phonetic-sweep.ts [--db <path>] [--negatives 500] [--alphas 0,0.25,0.5,0.75,1]
 *
 * 库以只读方式打开（不写 PRAGMA/不做迁移），可对正在使用的 ~/.meme/memes.db 跑。
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { defaultDbPath } from '../src/config.ts'
import { fromRow } from '../src/entries.ts'
import { CompiledMatcher, matchCompiled } from '../src/match/pipeline.ts'
import { makeRng } from '../src/lake.ts'
import type { Row } from '../src/db.ts'
import type { Meme, PatternSpec } from '../src/models.ts'

interface Case {
  id: string
  slice: string
  term?: string
  tokens?: string[]
  text: string
  expect: 'hit' | 'miss'
  score?: number
  note?: string
}

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`)
  return i >= 0 ? process.argv[i + 1] : undefined
}

function readCases(path: string): Case[] {
  return readFileSync(path, 'utf8').split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l) as Case)
}

function caseMeme(c: Case, idx: number): Meme {
  const pattern: PatternSpec = c.term
    ? { kind: 'lex', terms: [c.term] }
    : { kind: 'skeleton', tokens: c.tokens ?? [] }
  return {
    id: `case_${idx}`, name: c.term ?? (c.tokens ?? []).join(' '), aliases: [], class: 'word',
    lineage: { parent: null, mutation: null }, platform: [], state: 'observing',
    birth: { circa: null },
    matcher: {
      patterns: [pattern], exclude_surface: [],
      constraints: {
        standalone: false, sentence_final: false, forbid_inner: false,
        forbid_context: [], require_context: [], context_window: 12,
      },
    },
    card: { gist: '', usage: [], taboo: null, register: null, aggression: null },
    examples: [], drift: [],
    stats: { wild_freq_30d: 0, peak_freq: 0, last_seen: null, last_matched_round: 0 },
    wild_rounds: [], revived_pending: 0, created_at: '', updated_at: '',
  }
}

function evalCases(cases: Case[], alpha: number): { ok: number; bad: string[]; scores: string[] } {
  let ok = 0
  const bad: string[] = []
  const scores: string[] = []
  cases.forEach((c, i) => {
    const m = caseMeme(c, i)
    const hit = matchCompiled(new CompiledMatcher(m, { cli: alpha }), c.text, null)
    const got = hit !== null
    const want = c.expect === 'hit'
    if (got === want) ok += 1
    else bad.push(`${c.id} 期望${c.expect} 实际${got ? `hit(tier${hit!.tier})` : 'miss'} 「${c.text}」`)
    if (got && c.score !== undefined && hit!.phonetic_score !== undefined) {
      const diff = Math.abs(hit!.phonetic_score - c.score)
      if (diff > 0.002) scores.push(`${c.id} 期望 S=${c.score} 实际 ${hit!.phonetic_score.toFixed(3)}`)
    }
  })
  return { ok, bad, scores }
}

function loadDbMemes(db: DatabaseSync): Meme[] {
  const rows = db.prepare('SELECT * FROM memes').all() as Row[]
  return rows.map((r) => fromRow(r)).filter((m) => m.matcher !== null)
}

function sampleNegatives(db: DatabaseSync, n: number, seed = 42): string[] {
  const total = (db.prepare('SELECT COUNT(*) AS c FROM lake_comments').get() as Row).c as number
  if (!total) return []
  const rnd = makeRng(seed)
  const getOne = db.prepare('SELECT rpid, message FROM lake_comments LIMIT 1 OFFSET ?')
  const seen = new Set<number>()
  const out: string[] = []
  for (let tried = 0; out.length < n && tried < n * 10 + 200; tried++) {
    const row = getOne.get(Math.floor(rnd() * total)) as Row | undefined
    if (!row || seen.has(row.rpid as number)) continue
    seen.add(row.rpid as number)
    out.push(row.message as string)
  }
  return out
}

function evalNegatives(memes: Meme[], texts: string[], alpha: number): { fp: number; samples: string[] } {
  const matchers = memes.map((m) => new CompiledMatcher(m, { cli: alpha }))
  let fp = 0
  const samples: string[] = []
  for (const text of texts) {
    for (const cm of matchers) {
      const hit = matchCompiled(cm, text, null)
      if (!hit || hit.tier !== 2) continue
      fp += 1
      if (samples.length < 8) samples.push(`${text.slice(0, 30)} → ${cm.meme.name}「${hit.excerpt.slice(0, 12)}」S=${hit.phonetic_score?.toFixed(2)}`)
      break
    }
  }
  return { fp, samples }
}

const casesPath = arg('cases') ?? join('benchmarks', 'phonetic-v1', 'cases.jsonl')
const dbPath = arg('db') ?? defaultDbPath()
const negativeCount = Number(arg('negatives') ?? 500)
const alphas = (arg('alphas') ?? '0,0.25,0.5,0.75,1').split(',').map(Number).filter((x) => Number.isFinite(x))
const cases = readCases(casesPath)
const db = new DatabaseSync(dbPath, { readOnly: true })
const memes = loadDbMemes(db)
const negatives = sampleNegatives(db, negativeCount)
db.close()

console.log(`# phonetic sweep —— 切片 ${cases.length} 条；库 ${memes.length} 个 matcher 词条；负例 ${negatives.length} 条（${casesPath} / ${dbPath}）`)
console.log('# α\t切片通过\t语音误报(条)\t误报率')
let baseline = 0
const rows: string[] = []
for (const alpha of alphas) {
  if (alpha === 0) baseline = evalNegatives(memes, negatives, 0).fp
  const c = evalCases(cases, alpha)
  const n = evalNegatives(memes, negatives, alpha)
  const rate = negatives.length ? (n.fp / negatives.length) * 100 : 0
  rows.push(`α=${alpha}\t${c.ok}/${cases.length}\t${n.fp}\t${rate.toFixed(2)}%`)
  if (c.bad.length) console.log(`\n[α=${alpha}] 切片不符 ${c.bad.length} 条：\n  ${c.bad.join('\n  ')}`)
  if (c.scores.length) console.log(`  S 偏差：${c.scores.join('; ')}`)
  if (n.samples.length) console.log(`  语音误报样例：\n    ${n.samples.join('\n    ')}`)
}
console.log('')
for (const r of rows) console.log(r)
const baselineRow = rows.find((r) => r.startsWith('α=0'))
if (baselineRow) console.log(`\n基线（α=0）语音误报：${baseline} 条`)
console.log('\n提示：默认 α=0.5；切片 100% 且误报率可接受时保持；α 越高召回越高、误报越多。')
