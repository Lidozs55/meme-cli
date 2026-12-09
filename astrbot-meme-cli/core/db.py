"""SQLite single-file storage with application_id + user_version double guard."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .errors import db_foreign
from .version import APP_ID, PHONETIC_ENGINE, SCHEMA_VERSION

DDL = """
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
"""

_tx_depth: dict[int, int] = {}


def _exists_nonempty(db_path: str) -> bool:
    if db_path == ":memory:":
        return False
    try:
        return os.path.getsize(db_path) > 0
    except OSError:
        return False


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open (or create) a meme SQLite database with application_id + user_version guards."""
    path_str = str(db_path)
    fresh = not _exists_nonempty(path_str)
    if fresh and path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if fresh:
        conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    if fresh:
        conn.executescript(DDL)
        conn.execute(f"PRAGMA application_id={APP_ID}")
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        kv_set(conn, "phonetic_engine", PHONETIC_ENGINE)
        return conn

    app = int(conn.execute("PRAGMA application_id").fetchone()[0])
    ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if app != APP_ID:
        conn.close()
        raise db_foreign(f"{path_str}（application_id={app} user_version={ver}）")
    if ver > SCHEMA_VERSION:
        conn.close()
        raise db_foreign(f"{path_str} schema 版本 {ver} 高于当前代码的 {SCHEMA_VERSION}，请先升级程序")
    if ver < SCHEMA_VERSION:
        _migrate(conn, ver)
    return conn


def _migrate(conn: sqlite3.Connection, ver: int) -> None:
    def _cols(table: str) -> set[str]:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    if ver < 2:
        runs = _cols("surf_runs")
        if "status" not in runs:
            conn.execute("ALTER TABLE surf_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'")
        if "finished_at" not in runs:
            conn.execute("ALTER TABLE surf_runs ADD COLUMN finished_at TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS round_bumps ("
            "round_id INTEGER NOT NULL, bucket TEXT NOT NULL, key TEXT NOT NULL,"
            "cnt INTEGER NOT NULL DEFAULT 0, videos INTEGER NOT NULL DEFAULT 0,"
            "PRIMARY KEY (round_id, bucket, key))"
        )
    if ver < 3:
        cands = _cols("candidates")
        if "phonetic_key" not in cands:
            conn.execute("ALTER TABLE candidates ADD COLUMN phonetic_key TEXT")
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[None]:
    """Reentrant transaction context manager matching TS tx()."""
    cid = id(conn)
    depth = _tx_depth.get(cid, 0)
    if depth > 0:
        yield
        return
    _tx_depth[cid] = 1
    conn.execute("BEGIN")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        _tx_depth.pop(cid, None)


def kv_get(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM kv_meta WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row is not None else default


def kv_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO kv_meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def safe_backup(conn: sqlite3.Connection, dest_path: str | Path) -> None:
    """Consistent online snapshot using VACUUM INTO."""
    p = Path(dest_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn.execute("VACUUM INTO ?", (str(p),))
