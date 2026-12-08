/**
 * 读音层：pinyin-pro 的单句注音、多音字读音集合与模糊音归并码。
 *
 * 约定：
 * - 文本侧保留 `py`（上下文消歧后的首选读音）与 `pyAll`（该字全部无调读音）；
 * - 模式侧由编译期确定唯一目标读音，可用 `matcher.phonetic` 按片段覆写；
 * - 模糊音锁定三组：zh/z、ch/c、sh/s；ang/an、eng/en、ing/in；n/l（不含 f/h）。
 */
import { pinyin, polyphonic } from 'pinyin-pro'

/** 单个汉字的读音信息（文本侧）。 */
export interface CharReadings {
  /** 上下文消歧后的无调首选拼音；生僻字无读音时为空串。 */
  py: string
  /** 首选声调 1-4，轻声 0；无读音时 0。 */
  tone: number
  /** 全部无调读音（含首选，去重）。 */
  pyAll: string[]
  /** 首选读音的模糊音归并码集合。 */
  fuzzy: string[]
}

/** "hao2" → { py: 'hao', tone: 2 }；"le0" → { py: 'le', tone: 0 }。 */
export function splitTone(raw: string): { py: string; tone: number } {
  const s = raw.trim().toLowerCase().replace(/v/g, 'ü')
  const m = /^([a-zü]+)([0-5])$/.exec(s)
  if (!m) return { py: /^[a-zü]+$/.test(s) ? s : '', tone: 0 }
  const tone = Number(m[2])
  return { py: m[1], tone: tone === 5 ? 0 : tone }
}

const TONE_MARKS: Record<string, [string, number]> = {
  ā: ['a', 1], á: ['a', 2], ǎ: ['a', 3], à: ['a', 4],
  ē: ['e', 1], é: ['e', 2], ě: ['e', 3], è: ['e', 4],
  ī: ['i', 1], í: ['i', 2], ǐ: ['i', 3], ì: ['i', 4],
  ō: ['o', 1], ó: ['o', 2], ǒ: ['o', 3], ò: ['o', 4],
  ū: ['u', 1], ú: ['u', 2], ǔ: ['u', 3], ù: ['u', 4],
  ǖ: ['ü', 1], ǘ: ['ü', 2], ǚ: ['ü', 3], ǜ: ['ü', 4],
  ń: ['n', 2], ň: ['n', 3], ǹ: ['n', 4], ḿ: ['m', 2], m̀: ['m', 4],
}

/**
 * 解析 `matcher.phonetic` 的覆写值：接受数字声调（"mao2"/"lv4"）或注音符号（"māo"）。
 * 无任何声调信息时返回 tone = null（对应"同音异调"档，0.75）。
 */
export function parseOverrideReading(raw: string): { py: string; tone: number | null } {
  const src = raw.trim()
  if (!src) return { py: '', tone: null }
  let base = ''
  let tone: number | null = null
  for (const ch of src.toLowerCase()) {
    const mark = TONE_MARKS[ch]
    if (mark) {
      base += mark[0]
      tone = mark[1]
    } else if (/[0-5]/.test(ch)) {
      const n = Number(ch)
      tone = n === 5 ? 0 : n
    } else {
      base += ch
    }
  }
  return { py: base.replace(/v/g, 'ü'), tone }
}

/** 模糊音归并变体（集合语义：两侧集合有交集即视为模糊近音）。 */
export function fuzzyVariants(py: string): string[] {
  if (!py) return []
  const out = new Set<string>()
  const initials: string[] = []
  if (py.startsWith('zh')) initials.push(py, `z${py.slice(2)}`)
  else if (py.startsWith('ch')) initials.push(py, `c${py.slice(2)}`)
  else if (py.startsWith('sh')) initials.push(py, `s${py.slice(2)}`)
  else if (py.startsWith('z')) initials.push(py, `zh${py.slice(1)}`)
  else if (py.startsWith('c')) initials.push(py, `ch${py.slice(1)}`)
  else if (py.startsWith('s')) initials.push(py, `sh${py.slice(1)}`)
  else if (py.startsWith('n')) initials.push(py, `l${py.slice(1)}`)
  else if (py.startsWith('l')) initials.push(py, `n${py.slice(1)}`)
  else initials.push(py)
  for (const form of initials) {
    const finals: string[] = [form]
    if (form.endsWith('ang')) finals.push(`${form.slice(0, -3)}an`)
    else if (form.endsWith('an')) finals.push(`${form.slice(0, -2)}ang`)
    else if (form.endsWith('eng')) finals.push(`${form.slice(0, -3)}en`)
    else if (form.endsWith('en')) finals.push(`${form.slice(0, -2)}eng`)
    else if (form.endsWith('ing')) finals.push(`${form.slice(0, -3)}in`)
    else if (form.endsWith('in')) finals.push(`${form.slice(0, -2)}ing`)
    for (const f of finals) out.add(f)
  }
  return [...out]
}

/** 两个模糊音集合是否相交（模糊近音判定）。 */
export function fuzzyOverlap(a: string[] | undefined, b: string[] | undefined): boolean {
  if (!a?.length || !b?.length) return false
  const set = new Set(a)
  return b.some((x) => set.has(x))
}

/**
 * 整段汉字序列的单次注音：首选读音（上下文消歧）+ 每字全部读音。
 * 调用方只传汉字（或空串），返回数组与输入汉字逐位对齐。
 */
export function readCharSequence(hanSeq: string): CharReadings[] {
  if (!hanSeq) return []
  const chars = [...hanSeq]
  const primary = pinyin(hanSeq, { toneType: 'num', type: 'array' }) as string[]
  const all = polyphonic(hanSeq, { toneType: 'num', type: 'array' }) as string[][]
  const out: CharReadings[] = []
  for (let i = 0; i < chars.length; i++) {
    const p = splitTone(primary[i] ?? '')
    const pyAll = new Set<string>()
    for (const r of all[i] ?? []) {
      const q = splitTone(r)
      if (q.py) pyAll.add(q.py)
    }
    if (p.py) pyAll.add(p.py)
    out.push({
      py: p.py, tone: p.tone, pyAll: [...pyAll],
      fuzzy: p.py ? fuzzyVariants(p.py) : [],
    })
  }
  return out
}

/** 供候选同音关联用：汉字序列的去声调拼音键（无读音返回 null）。 */
const toneKeyCache = new Map<string, string | null>()
const TONE_KEY_CACHE_MAX = 2048

export function toneStrippedKey(text: string): string | null {
  const cached = toneKeyCache.get(text)
  if (cached !== undefined) return cached
  const han = [...text].filter((ch) => /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/.test(ch))
  let out: string | null = null
  if (han.length && han.length === [...text].length) {
    const readings = readCharSequence(han.join(''))
    if (readings.length !== han.length) return null
    const parts: string[] = []
    out = ''
    for (const r of readings) {
      if (!r.py) { out = null; break }
      parts.push(r.py)
    }
    if (out !== null) out = parts.join(' ')
  }
  toneKeyCache.set(text, out)
  if (toneKeyCache.size > TONE_KEY_CACHE_MAX) {
    const oldest = toneKeyCache.keys().next().value
    if (oldest !== undefined) toneKeyCache.delete(oldest)
  }
  return out
}
