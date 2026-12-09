/**
 * 存储维护（每轮 surf 完成后默认触发，见 surf/run.ts）：给两张无界增长的表加滚动边界。
 *
 * - round_bumps（轮次记账台账）只服务"崩溃半轮回滚/同轮重跑"。轮次 completed 之后
 *   永远用不到；半轮恢复发生在下一轮开局（recoverStaleRounds 在本函数之前）。
 *   → 只保留当前轮，更早的全删。
 * - phrase_daily（n-gram 日聚合）：约 90% 是终身仅出现 1–2 次的长尾流水。
 *   ① 硬保留：day 早于 daily_retention_days 的行删除（keyness 基线 8–97 天之外）；
 *   ② 长尾剔除：终身累计 ≤2、末次出现早于 daily_singleton_days、且不是任何候选词头的
 *      短语整词删除。删除的计数按天折入汇总行（ROLLUP_KEY），keyness 的全表背景总量
 *      （SUM(cnt) by day）保持不变；汇总行不会被任何词头查询命中。
 *   候选词头受保护：它们的 lifetimeCount/burst 序列不得被截断。
 * 全部在单事务内；失败只记录不抛出——维护不能让已完成的轮次失败。
 */
import type { DatabaseSync } from 'node:sqlite'
import type { LifecycleConfig } from './config.ts'
import type { Row } from './db.ts'
import { kvSet, PHONETIC_ENGINE, tx } from './db.ts'
import { validateAndCompile } from './induct/compileMatcher.ts'
import { nowIso, parseMatcherSpec } from './models.ts'
import { toneStrippedKey } from './phonetic/pinyin.ts'
import { roundDay } from './lake.ts'

/** 长尾折叠行的 phrase 键：含 NUL，不可能与任何真实归一化词头冲突。 */
export const ROLLUP_KEY = '\x00pruned'

export interface PruneResult {
  round_bumps: number
  daily_expired: number
  daily_singletons: number
  freed_pages: number
  error?: string
}

const dayBefore = (day: string, n: number): string => {
  const d = new Date(`${day}T00:00:00Z`)
  d.setUTCDate(d.getUTCDate() - n)
  return d.toISOString().slice(0, 10)
}

export function pruneStorage(db: DatabaseSync, cfg: LifecycleConfig, roundId: number): PruneResult {
  const res: PruneResult = { round_bumps: 0, daily_expired: 0, daily_singletons: 0, freed_pages: 0 }
  try {
    const today = roundDay(db, roundId)
    tx(db, () => {
      res.round_bumps = Number(db.prepare('DELETE FROM round_bumps WHERE round_id<?').run(roundId).changes)

      if (cfg.daily_retention_days > 0) {
        const cut = dayBefore(today, cfg.daily_retention_days)
        for (const t of ['phrase_daily', 'skel_daily'] as const) {
          res.daily_expired += Number(db.prepare(`DELETE FROM ${t} WHERE day<?`).run(cut).changes)
        }
      }

      if (cfg.daily_singleton_days > 0) {
        const cut = dayBefore(today, cfg.daily_singleton_days)
        db.exec('DROP TABLE IF EXISTS temp._prune')
        db.prepare(
          'CREATE TEMP TABLE _prune AS SELECT phrase FROM phrase_daily WHERE phrase<>? '
          + 'GROUP BY phrase HAVING SUM(cnt)<=2 AND MAX(day)<?',
        ).run(ROLLUP_KEY, cut)
        db.exec('DELETE FROM temp._prune WHERE phrase IN (SELECT head FROM candidates)')
        db.prepare(
          'INSERT INTO phrase_daily(phrase,day,cnt,videos) '
          + 'SELECT ?, day, SUM(cnt), 0 FROM phrase_daily WHERE phrase IN (SELECT phrase FROM temp._prune) GROUP BY day '
          + 'ON CONFLICT(phrase,day) DO UPDATE SET cnt=cnt+excluded.cnt',
        ).run(ROLLUP_KEY)
        res.daily_singletons = Number(
          db.prepare('DELETE FROM phrase_daily WHERE phrase IN (SELECT phrase FROM temp._prune)').run().changes,
        )
        db.exec('DROP TABLE temp._prune')
      }
    })
    // auto_vacuum=INCREMENTAL 的库（新建库默认）把空闲页还给文件系统；旧库为 NONE，
    // 空闲页留给后续写入复用——存储在稳态下有界，文件不再增长。
    const mode = Number((db.prepare('PRAGMA auto_vacuum').get() as Row).auto_vacuum)
    if (mode === 2) {
      const before = Number((db.prepare('PRAGMA freelist_count').get() as Row).freelist_count)
      db.exec('PRAGMA incremental_vacuum')
      res.freed_pages = before - Number((db.prepare('PRAGMA freelist_count').get() as Row).freelist_count)
    }
  } catch (e) {
    res.error = e instanceof Error ? e.message : String(e)
  }
  return res
}

export interface PhoneticRebuildResult {
  engine: string
  memes_updated: number
  candidates_updated: number
}

/**
 * 按当前端读音引擎（ts:pinyin-pro）在单事务内重建全部派生读音缓存：
 * - memes.matcher 中的 compiled_readings（不动除 updated_at 外的源字段）
 * - candidates.phonetic_key
 * - kv_meta.phonetic_engine
 */
export function rebuildPhoneticCache(db: DatabaseSync): PhoneticRebuildResult {
  let memesUpdated = 0
  let candidatesUpdated = 0
  const now = nowIso()
  tx(db, () => {
    const memeRows = db.prepare('SELECT id, matcher FROM memes WHERE matcher IS NOT NULL').all() as Row[]
    const updMeme = db.prepare('UPDATE memes SET matcher=?, updated_at=? WHERE id=?')
    for (const row of memeRows) {
      try {
        const spec = parseMatcherSpec(JSON.parse(row.matcher as string))
        validateAndCompile(spec)
        updMeme.run(JSON.stringify(spec), now, row.id as string)
        memesUpdated += 1
      } catch {
        // 损坏的 matcher 留待人工 iterate 修复，不阻断整库重建
      }
    }
    const candRows = db.prepare('SELECT cid, head FROM candidates').all() as Row[]
    const updCand = db.prepare('UPDATE candidates SET phonetic_key=? WHERE cid=?')
    for (const row of candRows) {
      const key = toneStrippedKey(row.head as string)
      updCand.run(key, row.cid as string)
      candidatesUpdated += 1
    }
    kvSet(db, 'phonetic_engine', PHONETIC_ENGINE)
  })
  return { engine: PHONETIC_ENGINE, memes_updated: memesUpdated, candidates_updated: candidatesUpdated }
}
