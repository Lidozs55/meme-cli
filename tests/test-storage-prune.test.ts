/** 存储滚动边界（maintenance.pruneStorage）：round_bumps 只留当前轮、phrase_daily 硬保留 + 长尾折叠、surf 默认触发。 */
import { describe, expect, it } from 'vitest'
import { bumpRound } from '../src/ledger.ts'
import { pruneStorage, ROLLUP_KEY } from '../src/maintenance.ts'
import { runSurf } from '../src/surf/run.ts'
import { fakeFetchRound, makeCfg, openDb, seedComments } from './helpers.ts'

const one = (db: ReturnType<typeof openDb>, sql: string, ...a: unknown[]): number =>
  Number((db.prepare(sql).get(...(a as never[])) as { c: number }).c)

function setup() {
  const { cfg } = makeCfg()
  const db = openDb(cfg)
  db.prepare("INSERT INTO surf_runs(round_id, started_at, status) VALUES(5, '2026-12-05T10:00:00', 'completed')").run()
  return { cfg, db }
}

describe('pruneStorage', () => {
  it('round_bumps 只保留当前轮', () => {
    const { cfg, db } = setup()
    bumpRound(db, 3, 'phrase_daily', '甲', '2026-12-01', 5, 2)
    bumpRound(db, 4, 'phrase_daily', '甲', '2026-12-03', 5, 2)
    bumpRound(db, 5, 'phrase_daily', '甲', '2026-12-05', 5, 2)
    const r = pruneStorage(db, cfg.lifecycle, 5)
    expect(r.error).toBeUndefined()
    expect(r.round_bumps).toBe(2)
    expect(one(db, 'SELECT COUNT(*) c FROM round_bumps WHERE round_id=5')).toBe(1)
    expect(one(db, 'SELECT COUNT(*) c FROM round_bumps WHERE round_id<5')).toBe(0)
  })

  it('硬保留：早于 daily_retention_days 的日行删除', () => {
    const { cfg, db } = setup()
    bumpRound(db, 1, 'phrase_daily', '老梗', '2026-06-01', 50, 5)
    bumpRound(db, 1, 'phrase_daily', '老梗', '2026-12-04', 50, 5)
    const r = pruneStorage(db, cfg.lifecycle, 5)
    expect(r.daily_expired).toBe(1)
    expect(one(db, "SELECT COUNT(*) c FROM phrase_daily WHERE phrase='老梗'")).toBe(1)
  })

  it('长尾折叠：终身≤2且久未出现的整词删除，背景总量经汇总行保持不变', () => {
    const { cfg, db } = setup()
    bumpRound(db, 1, 'phrase_daily', '长尾', '2026-11-20', 1, 1)       // 应删
    bumpRound(db, 1, 'phrase_daily', '长尾二', '2026-11-20', 2, 1)     // 应删（=2）
    bumpRound(db, 1, 'phrase_daily', '三次', '2026-11-20', 3, 1)       // 保留（>2）
    bumpRound(db, 1, 'phrase_daily', '新单例', '2026-12-04', 1, 1)     // 保留（太新）
    bumpRound(db, 1, 'phrase_daily', '候选头', '2026-11-20', 1, 1)     // 保留（候选词头受保护）
    db.prepare(
      "INSERT INTO candidates(cid,head,first_seen,last_seen,created_at,updated_at) VALUES('c_1','候选头','x','x','x','x')",
    ).run()
    const before = one(db, "SELECT SUM(cnt) c FROM phrase_daily WHERE day='2026-11-20'")
    const r = pruneStorage(db, cfg.lifecycle, 5)
    expect(r.daily_singletons).toBe(2)
    expect(one(db, "SELECT COUNT(*) c FROM phrase_daily WHERE phrase IN ('长尾','长尾二')")).toBe(0)
    for (const p of ['三次', '新单例', '候选头']) {
      expect(one(db, 'SELECT COUNT(*) c FROM phrase_daily WHERE phrase=?', p)).toBe(1)
    }
    // keyness 背景总量不变；汇总行不会被词头查询命中
    expect(one(db, "SELECT SUM(cnt) c FROM phrase_daily WHERE day='2026-11-20'")).toBe(before)
    expect(one(db, 'SELECT SUM(cnt) c FROM phrase_daily WHERE phrase=?', ROLLUP_KEY)).toBe(3)
  })

  it('幂等：重复执行不再改变任何计数', () => {
    const { cfg, db } = setup()
    bumpRound(db, 1, 'phrase_daily', '长尾', '2026-11-20', 1, 1)
    pruneStorage(db, cfg.lifecycle, 5)
    const snap = one(db, 'SELECT SUM(cnt) c FROM phrase_daily')
    const r2 = pruneStorage(db, cfg.lifecycle, 5)
    expect(r2.daily_singletons).toBe(0)
    expect(one(db, 'SELECT SUM(cnt) c FROM phrase_daily')).toBe(snap)
  })

  it('daily_singleton_days=0 / daily_retention_days=0 关闭对应策略', () => {
    const { cfg, db } = setup()
    bumpRound(db, 1, 'phrase_daily', '长尾', '2026-06-01', 1, 1)
    const r = pruneStorage(db, { ...cfg.lifecycle, daily_singleton_days: 0, daily_retention_days: 0 }, 5)
    expect(r.daily_expired + r.daily_singletons).toBe(0)
    expect(one(db, 'SELECT COUNT(*) c FROM phrase_daily')).toBe(1)
  })

  it('新建库启用 auto_vacuum=INCREMENTAL', () => {
    const { db } = setup()
    expect(one(db, 'SELECT auto_vacuum c FROM pragma_auto_vacuum')).toBe(2)
  })
})

describe('surf 默认触发维护', () => {
  it('runSurf 完成后自动清理旧轮台账并上报 zones.storage', async () => {
    const { cfg } = makeCfg()
    const db = openDb(cfg)
    bumpRound(db, 99, 'phrase_daily', '陈旧', '2026-01-01', 1, 1)
    db.prepare("INSERT INTO surf_runs(round_id, started_at, status) VALUES(99, '2026-01-01T00:00:00', 'completed')").run()
    seedComments(db, ['测试评论一', '测试评论二', '测试评论三'], undefined, 100)
    const out = await runSurf(db, cfg, { noFetch: true, fetch: fakeFetchRound() as never })
    const storage = out.payload.storage as { error?: string; round_bumps: number }
    expect(storage.error).toBeUndefined()
    expect(one(db, 'SELECT COUNT(*) c FROM round_bumps WHERE round_id<?', Number(out.payload.round))).toBe(0)
    expect(storage.round_bumps).toBeGreaterThanOrEqual(1)
  })
})
