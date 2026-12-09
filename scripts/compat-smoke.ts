/**
 * Cross-language SQLite compatibility smoke test (TypeScript side).
 *
 * Usage:
 *   npx tsx scripts/compat-smoke.ts seed <db_path>
 *   npx tsx scripts/compat-smoke.ts verify <db_path>
 */
import assert from 'node:assert/strict';
import { connect } from '../src/db.js';
import { addMeme } from '../src/induct/inductor.js';
import { lookup } from '../src/match/pipeline.js';
import { rebuildPhoneticCache } from '../src/maintenance.js';
import { PHONETIC_ENGINE, SCHEMA_VERSION } from '../src/version.js';
import type { InductionOutput } from '../src/models.js';

const [, , mode, dbPath] = process.argv;
if (!mode || !dbPath || !['seed', 'verify'].includes(mode)) {
  console.error('Usage: npx tsx scripts/compat-smoke.ts <seed|verify> <db_path>');
  process.exit(2);
}

const SAMPLES: InductionOutput[] = [
  {
    name: '豪猫',
    aliases: ['好猫'],
    class: 'word',
    card: { gist: '对可爱猫咪的谐音爱称', usage: ['这只豪猫真可爱'], aggression: '低' },
    examples: ['这只豪猫真可爱'],
    matcher: { patterns: [{ kind: 'lex', terms: ['豪猫'] }], constraints: {} },
  },
  {
    name: '一眼<ent>鉴定为<any>',
    aliases: [],
    class: 'template',
    card: { gist: '模仿鉴定体快速下结论', usage: ['一眼丁真鉴定为纯真'], aggression: '低' },
    examples: ['一眼丁真鉴定为纯真'],
    matcher: { patterns: [{ kind: 'skeleton', template: '一眼<ent>鉴定为<any>' }], constraints: {} },
  },
  {
    name: '启动接龙',
    aliases: [],
    class: 'interaction',
    card: { gist: '上文提作品名，下文接启动', usage: ['原神 -> 启动'], aggression: '低' },
    examples: ['原神 启动'],
    matcher: {
      patterns: [
        {
          kind: 'interaction',
          trigger: { lex: ['原神'] },
          response: { lex: ['启动'] },
          window: 4,
        },
      ],
      constraints: {},
    },
  },
];

const db = connect(dbPath);
try {
  if (mode === 'seed') {
    for (const s of SAMPLES) {
      addMeme(db, s, { force: true });
    }
    const ver = (db.prepare('PRAGMA user_version').get() as { user_version: number }).user_version;
    assert.equal(ver, SCHEMA_VERSION);
    const eng = (db.prepare("SELECT value FROM kv_meta WHERE key='phonetic_engine'").get() as { value: string } | undefined)?.value;
    assert.equal(eng, PHONETIC_ENGINE);
    console.log(`TS seed OK on ${dbPath} (engine=${eng})`);
  } else {
    // 1. Exact lexical hit (Tier 1)
    const h1 = lookup(db, '这只豪猫真可爱');
    assert.ok(h1.some((h) => h.name === '豪猫' && h.tier === 1), 'expected Tier 1 lex hit for 豪猫');

    // 2. Phonetic hit (Tier 2) — works even when DB was seeded by py:pypinyin (engine mismatch fallback)
    const h2 = lookup(db, '这只蚝猫真可爱');
    assert.ok(h2.some((h) => h.name === '豪猫' && h.tier === 2), 'expected Tier 2 phonetic hit for 蚝猫');

    // 3. Skeleton hit (Tier 1)
    const h3 = lookup(db, '一眼老王鉴定为高手');
    assert.ok(h3.some((h) => h.name === '一眼<ent>鉴定为<any>' && h.tier === 1), 'expected Tier 1 skeleton hit');

    // 4. Interaction hit (Tier 3)
    const h4 = lookup(db, '启动！', ['今晚玩原神吗', '启动！']);
    assert.ok(h4.some((h) => h.name === '启动接龙' && h.tier === 3), 'expected Tier 3 interaction hit');

    // 5. Rebuild phonetic cache to TS engine and re-verify
    const rb = rebuildPhoneticCache(db);
    assert.equal(rb.engine, PHONETIC_ENGINE);
    const h2After = lookup(db, '这只蚝猫真可爱');
    assert.ok(h2After.some((h) => h.name === '豪猫' && h.tier === 2), 'expected Tier 2 hit after rebuild');

    console.log(`TS verify OK on ${dbPath} (rebuilt=${rb.memes_updated} memes)`);
  }
} finally {
  db.close();
}
