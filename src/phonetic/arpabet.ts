/**
 * 英语读音层（Phase 5 写路径）：CMUdict 查词为主，未登录词（新造专名）退回自然拼读规则，
 * 统一产出“近似汉语拼音音节”。只服务 `surf` 候选关联与 `induct` 别名建议，不进实时匹配。
 *
 * 词典是 ISC 许可的 `cmu-pronouncing-dictionary`（135k 词条），按需异步加载；
 * 拼读规则覆盖词典盲区（模型名/新词），无异常表——不规则拼写交给词典。
 */
/** 近似拼音音节：声母 / 韵母 / 韵尾。 */
export interface Syllable {
  onset: string
  nucleus: string
  coda: string
}

const VOWELS = new Set(['AA', 'AE', 'AH', 'AO', 'AW', 'AY', 'EH', 'ER', 'EY', 'IH', 'IY', 'OW', 'OY', 'UH', 'UW'])

/** ARPAbet 元音 → 近似拼音韵母。 */
const NUCLEUS: Record<string, string> = {
  AA: 'a', AE: 'ai', AH: 'e', AO: 'ao', AW: 'ao', AY: 'ai',
  EH: 'ei', ER: 'er', EY: 'ei', IH: 'i', IY: 'i',
  OW: 'ou', OY: 'ui', UH: 'u', UW: 'u',
}

/** 辅音 → 近似拼音声母（音节首）。 */
const ONSET: Record<string, string> = {
  B: 'b', CH: 'ch', D: 'd', DH: 'd', F: 'f', G: 'g', HH: 'h', JH: 'j',
  K: 'k', L: 'l', M: 'm', N: 'n', NG: 'n', P: 'p', R: 'l', S: 's',
  SH: 'sh', T: 't', TH: 's', V: 'w', W: 'w', Y: 'y', Z: 'z', ZH: 'zh',
}

/** 词尾辅音：能作韵尾的留在 coda，其余补元音单独成音节。 */
const CODA_SYLLABLE: Record<string, string> = {
  B: 'be', D: 'de', F: 'fu', G: 'ge', JH: 'ji', K: 'ke', L: 'er', M: 'mu',
  P: 'pe', R: 'er', S: 'si', SH: 'shi', T: 'te', TH: 'si', V: 'fu',
  Z: 'zi', ZH: 'zhi', CH: 'chi',
}

/** 介音后的韵母（Y/W 与前辅音合并：miu/kuai）。 */
const GLIDE: Record<string, string> = {
  UW: 'iu', UH: 'iu', IY: 'i', IH: 'i', EH: 'ie', AA: 'ia', AO: 'iao', EY: 'ie', AH: 'ie',
  OW: 'uo', AW: 'iao', AY: 'iai',
}

function isVowel(phone: string): boolean {
  return VOWELS.has(phone)
}

/** 去重音数字并大写。 */
export function normalizePhones(raw: string): string[] {
  return raw.trim().split(/\s+/).filter(Boolean)
    .map((p) => p.replace(/[0-5]$/, ''))
    .filter((p) => p.length > 0)
}

/** 辅音簇拆出的增音韵母：齿擦音用 i，唇音用 o，其余用 e。 */
function epentheticVowel(phone: string): string {
  if (['S', 'Z', 'SH', 'ZH', 'CH', 'JH', 'R'].includes(phone)) return 'i'
  if (['B', 'P', 'M', 'F', 'V'].includes(phone)) return 'o'
  return 'e'
}

/**
 * 拼音拼写规则：y/w 作介音、零声母与 w+i 等不能按字母直接拼。
 * 只在两处用到：音节生成与拼音侧解析。
 */
export function spellSyllable(onset: string, nucleus: string, coda: string): string {
  if (onset === 'y') {
    if (nucleus === 'i') return `yi${coda}`
    if (nucleus === 'u' || nucleus === 'ü') return `yu${coda}`
    if (nucleus === 'ou') return `you${coda}`
    return `y${nucleus}${coda}`
  }
  if (onset === 'w') {
    if (nucleus === 'i' || nucleus === 'ui') return `wei${coda}`
    if (nucleus === 'u') return `wu${coda}`
    if (nucleus === 'ou') return `wo${coda}`
    return `w${nucleus}${coda}`
  }
  if (!onset) {
    if (nucleus === 'i') return `yi${coda}`
    if (nucleus === 'u') return `wu${coda}`
    if (nucleus === 'ü') return `yu${coda}`
    return `${nucleus}${coda}`
  }
  return `${onset}${nucleus}${coda}`
}

/** 音素串 → 近似拼音音节序列（Onset First 切分 + 词尾辅音补元音）。 */
export function phonesToSyllables(phones: string[]): Syllable[] {
  const out: Syllable[] = []
  let i = 0
  while (i < phones.length) {
    const cluster: string[] = []
    while (i < phones.length && !isVowel(phones[i])) cluster.push(phones[i++])
    if (i >= phones.length) {
      for (const p of cluster) emitCodaSyllable(out, p) // 纯辅音尾（"hmm"）
      break
    }
    const nucleusPhone = phones[i++]
    // 只看不消耗：后面还有元音时，这段辅音属于下一音节首音（最大首音原则）
    let j = i
    while (j < phones.length && !isVowel(phones[j])) j++
    const after = phones.slice(i, j)
    const hasNextVowel = j < phones.length

    // Y/W 作介音且前面还有辅音：并成单音节（mjuː → miu）
    const last = cluster[cluster.length - 1]
    const glide = (last === 'Y' || last === 'W') && cluster.length >= 2
      ? GLIDE[nucleusPhone]
      : undefined
    if (glide) {
      out.push({ onset: ONSET[cluster[cluster.length - 2]] ?? '', nucleus: glide, coda: '' })
    } else {
      for (const p of cluster.slice(0, -1)) emitClusterSyllable(out, p)
      const onset = last ? ONSET[last] ?? '' : ''
      out.push({ onset, nucleus: NUCLEUS[nucleusPhone] ?? 'e', coda: '' })
    }

    // 后面还有元音：辅音段留给下一音节，本音节无韵尾
    if (hasNextVowel) continue
    for (const p of after) {
      if (p === 'NG') out[out.length - 1].coda = 'ng'
      else if (p === 'N' || p === 'M') out[out.length - 1].coda = p === 'M' ? 'm' : 'n'
      else if (p === 'R') out[out.length - 1].coda = 'r'
      else emitCodaSyllable(out, p)
    }
    i = j
  }
  return out
}

function emitClusterSyllable(out: Syllable[], phone: string): void {
  const onset = ONSET[phone]
  if (!onset) return
  out.push({ onset, nucleus: epentheticVowel(phone), coda: '' })
}

function emitCodaSyllable(out: Syllable[], phone: string): void {
  const spelled = CODA_SYLLABLE[phone]
  if (spelled) {
    out.push(parsePinyinSyllable(spelled))
    return
  }
  const onset = ONSET[phone]
  if (onset) out.push({ onset, nucleus: epentheticVowel(phone), coda: '' })
}

let dictPromise: Promise<Record<string, string>> | null = null

function loadDict(): Promise<Record<string, string>> {
  dictPromise ??= import('cmu-pronouncing-dictionary')
    .then((m) => (m as { dictionary: Record<string, string> }).dictionary)
  return dictPromise
}

const phonesCache = new Map<string, string[] | null>()
const PHONES_CACHE_MAX = 4096

/** 该词是否在 CMUdict 中（用于区分“普通词”与新造专名）。 */
export async function isKnownWord(word: string): Promise<boolean> {
  const key = word.toLowerCase().replace(/[^a-z]/g, '')
  if (!key) return false
  const dict = await loadDict()
  return key in dict
}

/** 单词 → 音素串：词典优先，未登录词退回拼读规则。 */
export async function wordPhones(word: string): Promise<string[] | null> {
  const key = word.toLowerCase().replace(/[^a-z]/g, '')
  if (!key) return null
  const cached = phonesCache.get(key)
  if (cached !== undefined) return cached
  const dict = await loadDict()
  const stem = word.toLowerCase().replace(/['’]s$/i, '').replace(/[^a-z]/g, '')
  const raw = dict[key] ?? (stem && stem !== key ? dict[stem] : null) ?? null
  const phones = raw ? normalizePhones(raw) : graphemeToPhones(key)
  phonesCache.set(key, phones)
  if (phonesCache.size > PHONES_CACHE_MAX) {
    const oldest = phonesCache.keys().next().value
    if (oldest !== undefined) phonesCache.delete(oldest)
  }
  return phones
}

/** 拼写 → 近似音素（未登录词的兜底；精度低于词典，只求音节骨架）。 */
export function graphemeToPhones(word: string): string[] {
  let w = word.toLowerCase().replace(/[^a-z]/g, '')
  if (!w) return []
  // 词尾静音 e（claude → claud、make → mak）
  if (w.length > 3 && w.endsWith('e') && /[^aeiou]e$/.test(w)) w = w.slice(0, -1)
  const digraphs: Record<string, string[]> = {
    sh: ['SH'], ch: ['CH'], th: ['TH'], ph: ['F'], wh: ['W'], gh: ['G'],
    ck: ['K'], ng: ['NG'], qu: ['K', 'W'], oo: ['UW'], ee: ['IY'],
    ea: ['IY'], ou: ['OW'], ow: ['OW'], oi: ['OY'], oy: ['OY'],
    ai: ['EY'], ay: ['EY'], au: ['AO'], aw: ['AO'], ie: ['IY'], ei: ['EY'],
    oa: ['OW'], oe: ['OW'], ue: ['UW'], ew: ['UW'],
  }
  const single: Record<string, string> = {
    b: 'B', d: 'D', f: 'F', g: 'G', h: 'HH', j: 'JH', k: 'K', l: 'L',
    m: 'M', n: 'N', p: 'P', r: 'R', s: 'S', t: 'T', v: 'V', w: 'W', z: 'Z',
  }
  const vowels: Record<string, string> = { a: 'AE', e: 'EH', i: 'IH', o: 'AA', u: 'AH' }
  const out: string[] = []
  for (let i = 0; i < w.length;) {
    const two = w.slice(i, i + 2)
    if (digraphs[two]) {
      out.push(...digraphs[two])
      i += 2
      continue
    }
    const ch = w[i]
    if (vowels[ch]) out.push(vowels[ch])
    else if (ch === 'y') out.push(i === w.length - 1 ? 'IY' : 'Y')
    else if (ch === 'c') out.push(/[eiy]/.test(w[i + 1] ?? '') ? 'S' : 'K')
    else if (ch === 'q') out.push('K')
    else if (ch === 'x') out.push('K', 'S')
    else if (single[ch]) out.push(single[ch])
    i += 1
  }
  return out.length ? out : ['AH']
}

/** 一段英文（可含空格/标点）→ 每词的近似音节序列。 */
export async function englishWordsSyllables(text: string): Promise<Syllable[][]> {
  const words = text.match(/[A-Za-z]+(?:['’][A-Za-z]+)?/g) ?? []
  const out: Syllable[][] = []
  for (const w of words) {
    const phones = await wordPhones(w)
    if (!phones?.length) continue
    out.push(phonesToSyllables(phones))
  }
  return out
}

/** 拼音音节 → 结构（声母/韵母/韵尾），供比较层复用。 */
const PINYIN_INITIALS = [
  'zh', 'ch', 'sh', 'b', 'p', 'm', 'f', 'd', 't', 'n', 'l', 'g', 'k', 'h',
  'j', 'q', 'x', 'r', 'z', 'c', 's', 'y', 'w',
]

export function parsePinyinSyllable(py: string): Syllable {
  const s = py.trim().toLowerCase().replace(/v/g, 'ü')
  const onset = PINYIN_INITIALS.find((i) => s.startsWith(i)) ?? ''
  const final = s.slice(onset.length)
  if (final.endsWith('ng')) return { onset, nucleus: final.slice(0, -2), coda: 'ng' }
  if (final.endsWith('n')) return { onset, nucleus: final.slice(0, -1), coda: 'n' }
  return { onset, nucleus: final || s, coda: '' }
}
