/**
 * 富 Cell 流：归一化字级单元（汉字单字 / ASCII 字母数字段 / 槽位 / 标点），
 * 汉字单元按需挂载语音属性。整句分析结果按 raw 串走有界 LRU（默认 4096），
 * 避免扫描语料湖时内存无界增长。
 */
import { segment } from '../tokenize.ts'
import { readCharSequence, type CharReadings } from './pinyin.ts'

export type RichCellKind = 'han' | 'ascii' | 'slot' | 'punct'

export interface RichCell {
  kind: RichCellKind
  /** 汉字为单字；ascii 为连续字母数字；slot 为 <num>/<emo>/<at>/<url>；punct 为单字符。 */
  surface: string
  /** 原文起始偏移。 */
  start: number
  /** 原文结束偏移。 */
  end: number
  /** 以下仅 kind === 'han' 时惰性填充。 */
  py?: string
  tone?: number
  pyAll?: string[]
  fuzzy?: string[]
  initial?: string
}

const RE_HAN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/
/** 与提取层相同的槽位识别面（URL / 表情 / @），在字级流里保持整段不拆。 */
const RE_SUB = /^(https?:\/\/\S+|www\.\S+|b23\.tv\/\S+|bilibili\.com\/\S+|\[[^[\]\r\n]{1,128}\]|@[^\s@：:，,。！？~]{1,30})/
const RE_NUM = /^[0-9０-９]+(?:[.,，][0-9０-９]+)*[%％]?/
const RE_ASCII = /^[A-Za-z0-9]+/
const RE_WS = /^\s+/

function slotSurface(token: string): string {
  if (/^(https?|www\.|b23\.tv|bilibili\.com)/.test(token)) return '<url>'
  if (token.startsWith('[')) return '<emo>'
  return '<at>'
}

function buildCells(raw: string): RichCell[] {
  const cells: RichCell[] = []
  const push = (kind: RichCellKind, surface: string, start: number, end: number): void => {
    cells.push({ kind, surface, start, end })
  }
  let i = 0
  while (i < raw.length) {
    const rest = raw.slice(i)
    const ws = RE_WS.exec(rest)
    if (ws) { i += ws[0].length; continue } // 空白不产生单元（骨架跨空格与旧归一化 token 流一致）
    const sub = RE_SUB.exec(rest)
    if (sub) {
      push('slot', slotSurface(sub[0]), i, i + sub[0].length)
      i += sub[0].length
      continue
    }
    const ch = String.fromCodePoint(raw.codePointAt(i) ?? 0)
    if (RE_HAN.test(ch)) {
      push('han', ch, i, i + ch.length)
      i += ch.length
      continue
    }
    const num = RE_NUM.exec(rest)
    if (num) {
      push('slot', '<num>', i, i + num[0].length)
      i += num[0].length
      continue
    }
    const ascii = RE_ASCII.exec(rest)
    if (ascii) {
      push('ascii', ascii[0], i, i + ascii[0].length)
      i += ascii[0].length
      continue
    }
    push('punct', ch, i, i + ch.length)
    i += ch.length
  }
  return cells
}

/** 分词的字符区间（cut 无重叠覆盖原文；空白 token 剔除，供槽位"吞 1-3 个 token"复用）。 */
function buildWordSpans(raw: string): Array<[number, number]> {
  const spans: Array<[number, number]> = []
  let pos = 0
  for (const tok of segment(raw)) {
    const end = pos + tok.length
    if (tok.trim()) spans.push([pos, end])
    pos = end
  }
  return spans
}

/** 首字母归并类：模糊音 n/l 互相可替换，其余按首字母。 */
export function initialClass(initial: string | undefined): string {
  if (!initial) return ''
  return initial === 'n' ? 'l' : initial
}

/**
 * 一段文本的分析结果。所有派生数据惰性计算，同一 raw 串全局共享（LRU 缓存）。
 */
export class AnalyzedText {
  readonly raw: string
  private cellList: RichCell[] | null = null
  private phoneticReady = false
  private spanList: Array<[number, number]> | null = null
  private startIndexMap: Map<string, number[]> | null = null
  private literalIndexMap: Map<string, number[]> | null = null
  private cellTokenMap: number[] | null = null

  constructor(raw: string) {
    this.raw = raw
  }

  getCells(): RichCell[] {
    return (this.cellList ??= buildCells(this.raw))
  }

  getWordSpans(): Array<[number, number]> {
    return (this.spanList ??= buildWordSpans(this.raw))
  }

  /** 填充汉字单元的 py/tone/pyAll/fuzzy/initial（整句一次注音）。 */
  ensurePhonetic(): void {
    if (this.phoneticReady) return
    this.phoneticReady = true
    const hanCells = this.getCells().filter((c) => c.kind === 'han')
    if (!hanCells.length) return
    let readings: CharReadings[]
    try {
      readings = readCharSequence(hanCells.map((c) => c.surface).join(''))
    } catch {
      readings = []
    }
    if (readings.length !== hanCells.length) {
      // pinyin-pro 对极生僻字可能不逐字对齐：退回逐字注音
      readings = hanCells.map((c) => {
        try { return readCharSequence(c.surface)[0] ?? { py: '', tone: 0, pyAll: [], fuzzy: [] } }
        catch { return { py: '', tone: 0, pyAll: [], fuzzy: [] } }
      })
    }
    hanCells.forEach((cell, i) => {
      const r = readings[i]
      if (!r) return
      cell.py = r.py
      cell.tone = r.tone
      cell.pyAll = r.pyAll
      cell.fuzzy = r.fuzzy
      cell.initial = r.py ? r.py[0] : ''
    })
  }

  /**
   * 单元 → jieba token 下标（任意槽"吞 1-3 个 token"用）；不在任何 token 内为 -1。
   */
  getCellTokenMap(): number[] {
    if (this.cellTokenMap) return this.cellTokenMap
    const cells = this.getCells()
    const spans = this.getWordSpans()
    const cellToken = new Array<number>(cells.length).fill(-1)
    let t = 0
    for (let i = 0; i < cells.length; i++) {
      const off = cells[i].start
      while (t < spans.length && spans[t][1] <= off) t++
      cellToken[i] = t < spans.length && spans[t][0] <= off && off < spans[t][1] ? t : -1
    }
    this.cellTokenMap = cellToken
    return cellToken
  }

  /**
   * 语音候选起点索引：首音类 / ASCII 字首 / 字面 / 标点 / 槽位 → 单元下标序列。
   * 用于 Tier 2 扫描时按首音倒排预过滤，避免每条文本 × 每个词条全量扫描。
   * `literalOnly`（Tier 1 字面）只建字面键，不触发注音。
   */
  getStartIndex(literalOnly = false): Map<string, number[]> {
    if (literalOnly) {
      if (this.literalIndexMap) return this.literalIndexMap
    } else {
      this.ensurePhonetic()
      if (this.startIndexMap) return this.startIndexMap
    }
    const map = new Map<string, number[]>()
    const add = (key: string, idx: number): void => {
      const list = map.get(key)
      if (list) list.push(idx)
      else map.set(key, [idx])
    }
    this.getCells().forEach((cell, i) => {
      if (cell.kind === 'han') {
        add(`x:${cell.surface}`, i)
        if (literalOnly) return
        if (cell.initial) add(`h:${initialClass(cell.initial)}`, i)
        for (const py of cell.pyAll ?? []) {
          if (py) add(`h:${initialClass(py[0])}`, i)
        }
      } else if (cell.kind === 'ascii') {
        const lower = cell.surface.toLowerCase()
        add(`a:${lower}`, i)
        add(`x:${lower}`, i)
        // ASCII 缩写段的字首也是"汉字段起点"的候选（如 `wd无需多言`）
        if (!literalOnly) add(`h:${initialClass(lower[0])}`, i)
      } else if (cell.kind === 'punct') {
        add(`p:${cell.surface}`, i)
        add(`x:${cell.surface}`, i)
      } else {
        add(`s:${cell.surface}`, i)
      }
    })
    if (literalOnly) this.literalIndexMap = map
    else this.startIndexMap = map
    return map
  }
}

/** 有界 LRU（按 raw 串）。扫描语料湖时防止整句分析结果无界累积。 */
export const ANALYSIS_LRU_MAX = 4096
const analysisCache = new Map<string, AnalyzedText>()

export function analyze(raw: string): AnalyzedText {
  const hit = analysisCache.get(raw)
  if (hit) {
    analysisCache.delete(raw)
    analysisCache.set(raw, hit)
    return hit
  }
  const at = new AnalyzedText(raw)
  analysisCache.set(raw, at)
  if (analysisCache.size > ANALYSIS_LRU_MAX) {
    const oldest = analysisCache.keys().next().value
    if (oldest !== undefined) analysisCache.delete(oldest)
  }
  return at
}

/** 测试/压测用：清空整句分析缓存。 */
export function clearAnalysisCache(): void {
  analysisCache.clear()
}

export function analysisCacheSize(): number {
  return analysisCache.size
}
