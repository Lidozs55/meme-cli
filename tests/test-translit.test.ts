/** Phase 5 跨语种空耳：词典/拼读 → 拼音音节、1 词对 1–3 汉字音节对齐、写路径提示。 */
import { describe, expect, it } from 'vitest'
import {
  englishWordsSyllables, parsePinyinSyllable, phonesToSyllables, spellSyllable, wordPhones,
} from '../src/phonetic/arpabet.ts'
import {
  alignmentDistance, clearTranslitCaches, hanSyllables, phrasePhoneticKey,
  transliterationScore, TRANSLIT_MIN_SCORE,
} from '../src/phonetic/translit.ts'
import { transliterationRefs, transliterationSuggestions } from '../src/detect/translit.ts'
import { save as saveMeme } from '../src/entries.ts'
import { makeCfg, makeMeme, openDb } from './helpers.ts'

const spell = (syls: { onset: string; nucleus: string; coda: string }[]): string[] =>
  syls.map((s) => spellSyllable(s.onset, s.nucleus, s.coda))

describe('词典与拼读（ARPAbet → 拼音音节）', () => {
  it('CMUdict 命中：音素按最大首音切音节并补增音', () => {
    expect(spell(phonesToSyllables(['K', 'L', 'AO', 'D']))).toEqual(['ke', 'lao', 'de'])
    expect(spell(phonesToSyllables(['G', 'AA', 'D']))).toEqual(['ga', 'de'])
    expect(spell(phonesToSyllables(['HH', 'EH', 'V', 'IY']))).toEqual(['hei', 'wei'])
  })

  it('Niko 走词典读音 → ni-kou（日常/梗用读法，非“尼科”译法）', async () => {
    const words = await englishWordsSyllables('Niko')
    expect(words.map(spell)).toEqual([['ni', 'kou']])
  })

  it('未登录词走拼读兜底（无异常表）', async () => {
    expect(await wordPhones('deepseek')).not.toBeNull() // 词典没有该词
    const words = await englishWordsSyllables('deepseek')
    expect(words.map(spell)).toEqual([['di', 'po', 'si', 'ke']])
    expect(spell(phonesToSyllables(await wordPhones('grok') as string[]))).toEqual(['ge', 'la', 'ke'])
  })

  it('拼音音节解析：声母/韵母/韵尾', () => {
    expect(parsePinyinSyllable('ke')).toEqual({ onset: 'k', nucleus: 'e', coda: '' })
    expect(parsePinyinSyllable('lao')).toEqual({ onset: 'l', nucleus: 'ao', coda: '' })
    expect(parsePinyinSyllable('feng')).toEqual({ onset: 'f', nucleus: 'e', coda: 'ng' })
    expect(parsePinyinSyllable('yin')).toEqual({ onset: 'y', nucleus: 'i', coda: 'n' })
  })
})

describe('音译相似度', () => {
  const positive: Array<[string, string]> = [
    ['Claude', '克劳德'],
    ['heavy god', '还未尬到'],
    ['iPhone', '爱疯'],
    ['Niko', '尼科'],
    ['Grok', '格洛克'],
    ['Mujica', '母鸡卡'],
  ]

  const negative: Array<[string, string]> = [
    ['music', '大学习'],
    ['falcons', '已严肃'],
    ['deepseek', '大学习'],
    ['Claude', '已严肃'],
    ['iPhone', '大学习'],
    ['niko', '大学习'],
    ['play', '魔了'],
    ['follow', '魔了'],
    ['hhh', '齁齁齁'],
    ['UI', '鱼来'],
    ['is', '笑死'],
    ['Follow', '爆了'],
    ['Pro', '魔了'],
    ['pizza', '还未尬到'],
    ['true', '最的一集'],
    ['grok', '已严肃'],
    ['falcons', '母鸡卡'],
  ]

  it('音译对不低于门槛（§5 写路径提示）', async () => {
    for (const [en, zh] of positive) {
      const score = await transliterationScore(en, zh)
      expect(score, `${en} ↔ ${zh}`).not.toBeNull()
      expect(score as number, `${en} ↔ ${zh}`).toBeGreaterThanOrEqual(TRANSLIT_MIN_SCORE)
    }
  })

  it('无关对低于门槛', async () => {
    for (const [en, zh] of negative) {
      const score = await transliterationScore(en, zh)
      if (score !== null) expect(score, `${en} ↔ ${zh}`).toBeLessThan(TRANSLIT_MIN_SCORE)
    }
  })

  it('普通小写词典词与缩写不参与空耳发现（借词走显式别名）', async () => {
    expect(await transliterationScore('baby', '北鼻')).toBeNull()
    expect(await transliterationScore('play', '魔了')).toBeNull()
    expect(await transliterationScore('UI', '鱼来')).toBeNull()
  })

  it('对齐约束：1 词最多对 3 汉字音节；支持混排空耳；单字梗不参与', async () => {
    const music = await englishWordsSyllables('music')
    expect(alignmentDistance(music, hanSyllables('大学习')!)).not.toBeNull()
    expect(alignmentDistance(music, hanSyllables('还未尬到')!)).toBeNull()
    expect(await transliterationScore('Claude大小姐', '克劳德大小姐')).toBe(1)
    expect(await transliterationScore('Claude大小姐', '克劳德大笑姐')).toBeGreaterThanOrEqual(TRANSLIT_MIN_SCORE)
    expect(await transliterationScore('Pro大小姐', '魔了大小姐')).toBeNull()
    expect(await transliterationScore('Claude大小姐', '克劳德已严肃')).toBeLessThan(TRANSLIT_MIN_SCORE)
    expect(await transliterationScore('bus', '巴')).toBeNull()
    expect(await transliterationScore('Claude', '克劳德')).toBe(1)
  })
})

describe('写路径接入（surf 关联 / induct 建议）', () => {
  it('候选头与既有中文词条互为音译（含混排）→ transliteration 关联', async () => {
    const { cfg } = makeCfg()
    const db = openDb(cfg)
    saveMeme(db, makeMeme({ id: 'm_0400', name: '克劳德', matcher: null }))
    saveMeme(db, makeMeme({ id: 'm_0404', name: '克劳德大小姐', matcher: null }))
    const refs = await transliterationRefs(db, 'Claude')
    expect(refs[0]).toEqual({ id: 'm_0400', type: 'transliteration', score: 1 })
    expect(await transliterationRefs(db, 'Claude大小姐')).toEqual([
      { id: 'm_0404', type: 'transliteration', score: 1 },
    ])
    expect(await phrasePhoneticKey('Claude大小姐')).toBe('ke lao de da xiao jie')
  })

  it('induct 建议：英文词条 ↔ 库内中文词条（tombstone 跳过）', async () => {
    const { cfg } = makeCfg()
    const db = openDb(cfg)
    saveMeme(db, makeMeme({ id: 'm_0401', name: '克劳德', matcher: null }))
    saveMeme(db, makeMeme({ id: 'm_0402', name: '尼科', matcher: null, state: 'tombstone' }))
    const list = await transliterationSuggestions(db, { id: 'm_0403', name: 'Claude', aliases: [] })
    expect(list).toEqual([{ id: 'm_0401', name: '克劳德', score: 1 }])
  })

  it('缓存可清空（长驻进程/测试隔离）', async () => {
    clearTranslitCaches()
    expect(await transliterationScore('Claude', '克劳德')).toBeGreaterThan(0.9)
  })
})
