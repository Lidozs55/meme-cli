/** matcher 编译与校验：归纳描述 → 可执行匹配器。不合法抛 MatcherError（上游降级为纯向量词条）。 */
import { compileLiteral, compileSkeleton, extractTargetReadings } from '../match/units.ts'
import type { InteractionSide, MatcherSpec, PatternSpec } from '../models.ts'
import { parseOverrideReading } from '../phonetic/pinyin.ts'

const VALID_SLOTS = new Set(['<num>', '<ent>', '<emo>', '<url>', '<at>', '<any>'])

/** 非空且非槽位的字面 token 数。纯槽位模式会匹配一切文本，等价于无模式。 */
function literalCount(tokens: string[]): number {
  return tokens.filter((t) => t.trim() && !(t.startsWith('<') && t.endsWith('>'))).length
}

const clean = (xs: string[]): string[] => xs.filter((t) => t && t.trim()).map((t) => t.trim())

function validateSide(side: InteractionSide, label: string): { lex: string[]; skel: string[] } {
  const lex = clean(side.lex ?? [])
  const skel = clean(side.skel ?? [])
  const hasTrigger = lex.length > 0 || literalCount(skel) >= 1
  if (!hasTrigger) throw new MatcherError(`interaction 的 ${label} 需要非空且含字面的 lex 或 skel`)
  for (const t of skel) {
    if (t.startsWith('<') && !VALID_SLOTS.has(t)) throw new MatcherError(`未知槽位 ${t}`)
  }
  if (skel.length) compileSkeleton(skel)
  for (const t of lex) compileLiteral(t)
  return { lex, skel }
}

/** 校验 phonetic 覆写：长度必须等于片段汉字数，值必须能解析出读音。 */
function validatePhonetic(phonetic: Record<string, string[]> | undefined): void {
  if (!phonetic) return
  for (const [key, values] of Object.entries(phonetic)) {
    if (!key.trim()) throw new MatcherError('matcher.phonetic 含空片段')
    if (!Array.isArray(values) || !values.length) throw new MatcherError(`matcher.phonetic["${key}"] 需要非空读音数组`)
    const hanCount = [...key].filter((ch) => /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/.test(ch)).length
    if (hanCount !== values.length) {
      throw new MatcherError(`matcher.phonetic["${key}"] 读音数 ${values.length} 与汉字数 ${hanCount} 不一致`)
    }
    for (const v of values) {
      const parsed = parseOverrideReading(v)
      if (!parsed.py || !/^[a-zü]+$/.test(parsed.py)) {
        throw new MatcherError(`matcher.phonetic["${key}"] 含非法读音 "${v}"（用数字声调 "mao2" 或注音符号 "māo"）`)
      }
      if (parsed.tone !== null && (parsed.tone < 0 || parsed.tone > 4)) {
        throw new MatcherError(`matcher.phonetic["${key}"] 声调越界 "${v}"（0-4）`)
      }
    }
  }
}

export function validateAndCompile(spec: MatcherSpec): MatcherSpec {
  if (!spec.patterns.length) throw new MatcherError('patterns 为空')
  if (spec.phonetic_strength !== undefined
    && (spec.phonetic_strength < 0 || spec.phonetic_strength > 1)) {
    throw new MatcherError('matcher.phonetic_strength 必须在 [0, 1]')
  }
  if (spec.exclude_surface?.some((s) => !s.trim())) throw new MatcherError('matcher.exclude_surface 含空串')
  validatePhonetic(spec.phonetic)
  const compiledReadings: Record<string, string[]> = {}
  const recordLiteral = (text: string): void => {
    const r = extractTargetReadings(text, spec.phonetic)
    if (r.length && r.every(Boolean)) compiledReadings[text] = r
  }
  for (const p of spec.patterns) {
    if (p.kind === 'lex') {
      p.terms = clean(p.terms)
      if (!p.terms.length) throw new MatcherError('lex 模式缺少非空 terms')
      for (const t of p.terms) {
        compileLiteral(t, spec.phonetic)
        recordLiteral(t)
      }
    } else if (p.kind === 'skeleton') {
      p.tokens = clean(p.tokens)
      if (!p.tokens.length) throw new MatcherError('skeleton 模式缺少 tokens')
      if (literalCount(p.tokens) < 1) throw new MatcherError('skeleton 模式需至少一个字面 token（纯槽位会匹配一切）')
      for (const t of p.tokens) {
        if (t.startsWith('<') && !VALID_SLOTS.has(t)) throw new MatcherError(`未知槽位 ${t}`)
      }
      compileSkeleton(p.tokens, spec.phonetic)
      for (const t of p.tokens) if (!(t.startsWith('<') && t.endsWith('>'))) recordLiteral(t)
    } else if (p.kind === 'interaction') {
      p.trigger = validateSide(p.trigger, 'trigger')
      p.response = validateSide(p.response, 'response')
      for (const side of [p.trigger, p.response]) {
        for (const t of side.lex ?? []) recordLiteral(t)
        for (const t of side.skel ?? []) if (!(t.startsWith('<') && t.endsWith('>'))) recordLiteral(t)
      }
    } else {
      throw new MatcherError(`未知模式类型 ${(p as PatternSpec).kind}`)
    }
  }
  if (Object.keys(compiledReadings).length) spec.compiled_readings = compiledReadings
  else delete spec.compiled_readings
  for (const f of [...spec.constraints.forbid_context, ...spec.constraints.require_context]) {
    if (!f.trim()) throw new MatcherError('约束词表含空串')
  }
  return spec
}

/** matcher 校验失败（上游降级为纯向量词条或转修订反馈）。 */
export class MatcherError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'MatcherError'
  }
}
