-- meme-cli SQLite Schema (Single Source of Truth)
-- application_id = 0x4d454d46 ('MEMF')
-- user_version   = 3
--
-- Cross-language contract shared by dsh-meme-cli (TypeScript / node:sqlite)
-- and astrbot-meme-cli (Python / sqlite3).
-- Any table or column change MUST update this file and increment user_version first.
--
-- Recommended PRAGMAs on fresh DB creation:
--   PRAGMA auto_vacuum = INCREMENTAL;
--   PRAGMA journal_mode = WAL;
--   PRAGMA busy_timeout = 5000;
--   PRAGMA application_id = 1296387398; -- 0x4d454d46 ('MEMF')
--   PRAGMA user_version = 3;
--
-- Well-known kv_meta keys:
--   phonetic_engine : 'ts:pinyin-pro' | 'py:pypinyin'
--   seq_c / seq_m   : monotonic candidate / meme sequence counters
--   surf_round      : latest completed surf round_id
--   surf_lock       : JSON lock { pid, started_at }
--   surf_hotwords   : JSON array of hot keywords from latest surf
--   signals_done_round : latest round_id processed by signals
--   generic_auto / generic_allow : JSON string arrays of ban / allow heads

CREATE TABLE IF NOT EXISTS kv_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS surf_runs (
  round_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at   TEXT NOT NULL,
  fetched      INTEGER NOT NULL DEFAULT 0,
  new_videos   INTEGER NOT NULL DEFAULT 0,
  new_comments INTEGER NOT NULL DEFAULT 0,
  degraded     INTEGER NOT NULL DEFAULT 0,
  note         TEXT,
  status       TEXT NOT NULL DEFAULT 'completed',
  finished_at  TEXT
);

CREATE TABLE IF NOT EXISTS round_bumps (
  round_id INTEGER NOT NULL,
  bucket   TEXT NOT NULL,
  key      TEXT NOT NULL,
  cnt      INTEGER NOT NULL DEFAULT 0,
  videos   INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (round_id, bucket, key)
);

CREATE TABLE IF NOT EXISTS lake_videos (
  aid         INTEGER PRIMARY KEY,
  bvid        TEXT,
  title       TEXT,
  rid         INTEGER,
  up_mid      INTEGER,
  up_name     TEXT,
  pubdate     INTEGER,
  reply_count INTEGER,
  fetched_at  TEXT NOT NULL,
  source      TEXT NOT NULL DEFAULT 'popular',
  round_id    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_lvideo_round ON lake_videos(round_id);

CREATE TABLE IF NOT EXISTS lake_comments (
  rpid       INTEGER PRIMARY KEY,
  oid        INTEGER NOT NULL,
  root       INTEGER NOT NULL DEFAULT 0,
  parent     INTEGER NOT NULL DEFAULT 0,
  mid        INTEGER NOT NULL DEFAULT 0,
  message    TEXT NOT NULL,
  ctime      INTEGER NOT NULL,
  likes      INTEGER NOT NULL DEFAULT 0,
  fetched_at TEXT NOT NULL,
  round_id   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_lake_oid ON lake_comments(oid);
CREATE INDEX IF NOT EXISTS idx_lake_ctime ON lake_comments(ctime);

CREATE TABLE IF NOT EXISTS lake_comment_images (
  rpid      INTEGER NOT NULL,
  url       TEXT NOT NULL,
  phash     TEXT,
  width     INTEGER NOT NULL DEFAULT 0,
  height    INTEGER NOT NULL DEFAULT 0,
  round_id  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (rpid, url)
);
CREATE INDEX IF NOT EXISTS idx_img_round ON lake_comment_images(round_id);

CREATE TABLE IF NOT EXISTS phrase_daily (
  phrase TEXT NOT NULL,
  day    TEXT NOT NULL,
  cnt    INTEGER NOT NULL DEFAULT 0,
  videos INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (phrase, day)
);

CREATE TABLE IF NOT EXISTS skel_daily (
  skel   TEXT NOT NULL,
  day    TEXT NOT NULL,
  cnt    INTEGER NOT NULL DEFAULT 0,
  videos INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (skel, day)
);

CREATE TABLE IF NOT EXISTS meme_hit_daily (
  meme_id TEXT NOT NULL,
  day     TEXT NOT NULL,
  cnt     INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (meme_id, day)
);

CREATE TABLE IF NOT EXISTS candidates (
  cid             TEXT PRIMARY KEY,
  head            TEXT NOT NULL,
  kind_guess      TEXT NOT NULL DEFAULT 'word',
  channel         TEXT NOT NULL DEFAULT 'phrase',
  state           TEXT NOT NULL DEFAULT 'pending',
  z_score         REAL,
  distinct_videos INTEGER NOT NULL DEFAULT 0,
  distinct_ups    INTEGER NOT NULL DEFAULT 0,
  first_seen      TEXT NOT NULL,
  last_seen       TEXT NOT NULL,
  surfs_seen      INTEGER NOT NULL DEFAULT 0,
  last_round      INTEGER NOT NULL DEFAULT 0,
  triggered_at    TEXT,
  rejected_at     TEXT,
  reject_reason   TEXT,
  evidence_usages TEXT NOT NULL DEFAULT '[]',
  related         TEXT NOT NULL DEFAULT '[]',
  phonetic_key    TEXT,
  provenance      TEXT NOT NULL DEFAULT 'bilibili',
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cand_state ON candidates(state);

CREATE TABLE IF NOT EXISTS cand_video (
  cid    TEXT NOT NULL,
  aid    INTEGER NOT NULL,
  up_mid INTEGER NOT NULL DEFAULT 0,
  ts     TEXT NOT NULL,
  PRIMARY KEY (cid, aid)
);

CREATE TABLE IF NOT EXISTS memes (
  id              TEXT PRIMARY KEY,
  name            TEXT NOT NULL,
  aliases         TEXT NOT NULL DEFAULT '[]',
  class           TEXT NOT NULL DEFAULT 'word',
  lineage         TEXT NOT NULL DEFAULT '{}',
  platform        TEXT NOT NULL DEFAULT '[]',
  state           TEXT NOT NULL DEFAULT 'observing',
  birth           TEXT NOT NULL DEFAULT '{}',
  matcher         TEXT,
  card            TEXT NOT NULL,
  examples        TEXT NOT NULL DEFAULT '[]',
  drift           TEXT NOT NULL DEFAULT '[]',
  stats           TEXT NOT NULL DEFAULT '{}',
  wild_rounds     TEXT NOT NULL DEFAULT '[]',
  revived_pending INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meme_state ON memes(state);

CREATE VIRTUAL TABLE IF NOT EXISTS memes_fts USING fts5(
  meme_id UNINDEXED,
  name, aliases, gist, examples,
  tokenize = 'unicode61'
);

CREATE TABLE IF NOT EXISTS meme_vectors (
  meme_id TEXT NOT NULL,
  idx     INTEGER NOT NULL,
  text    TEXT NOT NULL,
  dim     INTEGER NOT NULL,
  vec     BLOB NOT NULL,
  PRIMARY KEY (meme_id, idx)
);

CREATE TABLE IF NOT EXISTS notes (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  meme_id    TEXT,
  head       TEXT,
  content    TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
  seq     INTEGER PRIMARY KEY AUTOINCREMENT,
  meme_id TEXT NOT NULL,
  action  TEXT NOT NULL,
  source  TEXT NOT NULL,
  payload TEXT NOT NULL,
  ts      TEXT NOT NULL
);
