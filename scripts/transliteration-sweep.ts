/**
 * 音译层标定：跨语种空耳相似度阈值（Phase 5 写路径）。
 *
 *   1. 在 benchmarks/transliteration-v1/cases.jsonl 上逐对打分（hit=应命中，miss=应拒）；
 *   2. 扫阈值，输出准确率 / 误报清单，供 `TRANSLIT_MIN_SCORE` 标定。
 *
 * 用法：
 *   npx tsx scripts/transliteration-sweep.ts [--cases <path>] [--threshold 0.62]
 */
import { readFileSync } from 'node:fs'
import { transliterationScore, TRANSLIT_MIN_SCORE } from '../src/phonetic/translit.ts'

interface Case {
  id: string
  en: string
  zh: string
  expect: 'hit' | 'miss'
  note?: string
}

function arg(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`)
  return i >= 0 ? process.argv[i + 1] : undefined
}

function readCases(path: string): Case[] {
  return readFileSync(path, 'utf8').split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l) as Case)
}

const cases = readCases(arg('cases') ?? 'benchmarks/transliteration-v1/cases.jsonl')
const scores = new Map<string, number | null>()
for (const c of cases) scores.set(c.id, await transliterationScore(c.en, c.zh))

const fmt = (x: number | null): string => (x === null ? '  n/a' : x.toFixed(3))
console.log('用例打分：')
for (const c of cases) {
  const s = scores.get(c.id) ?? null
  const pass = s !== null && s >= TRANSLIT_MIN_SCORE
  const ok = (c.expect === 'hit') === pass
  console.log(
    `${ok ? '✓' : '✗'} ${c.id} ${(c.expect === 'hit' ? 'hit ' : 'miss')} `
    + `${c.en.padEnd(11)} ↔ ${c.zh.padEnd(5)} S=${fmt(s)}${c.note ? `  # ${c.note}` : ''}`,
  )
}

console.log('\n阈值扫描（hit 需 ≥θ，miss 需 <θ）：')
for (let t = 0.4; t <= 0.8001; t += 0.02) {
  let ok = 0
  const bad: string[] = []
  for (const c of cases) {
    const s = scores.get(c.id) ?? null
    const pass = s !== null && s >= t
    if ((c.expect === 'hit') === pass) ok += 1
    else bad.push(`${c.id}(S=${fmt(s)})`)
  }
  console.log(`θ=${t.toFixed(2)}  准确 ${ok}/${cases.length}${bad.length ? `  错：${bad.join(' ')}` : ''}`)
}
