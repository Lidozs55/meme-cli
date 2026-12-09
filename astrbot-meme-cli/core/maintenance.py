"""Storage maintenance and cross-engine phonetic cache rebuild."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from .db import kv_set, tx
from .induct.compile_matcher import validate_and_compile
from .lake import round_day
from .models import now_iso, parse_matcher_spec
from .phonetic.pinyin import tone_stripped_key
from .version import PHONETIC_ENGINE

ROLLUP_KEY = "\x00pruned"


@dataclass(slots=True)
class PruneResult:
    round_bumps: int = 0
    daily_expired: int = 0
    daily_singletons: int = 0
    freed_pages: int = 0
    error: str | None = None


@dataclass(slots=True)
class PhoneticRebuildResult:
    engine: str
    memes_updated: int
    candidates_updated: int


def _day_before(day: str, n: int) -> str:
    d = datetime.strptime(day, "%Y-%m-%d").date()
    return (d - timedelta(days=n)).isoformat()


def prune_storage(
    conn: sqlite3.Connection,
    round_id: int,
    daily_retention_days: int = 120,
    daily_singleton_days: int = 14,
) -> PruneResult:
    res = PruneResult()
    try:
        today = round_day(conn, round_id)
        with tx(conn):
            res.round_bumps = conn.execute(
                "DELETE FROM round_bumps WHERE round_id<?", (round_id,)
            ).rowcount

            if daily_retention_days > 0:
                cut = _day_before(today, daily_retention_days)
                for tbl in ("phrase_daily", "skel_daily"):
                    res.daily_expired += conn.execute(
                        f"DELETE FROM {tbl} WHERE day<?", (cut,)
                    ).rowcount

            if daily_singleton_days > 0:
                cut = _day_before(today, daily_singleton_days)
                conn.execute("DROP TABLE IF EXISTS temp._prune")
                conn.execute(
                    "CREATE TEMP TABLE _prune AS SELECT phrase FROM phrase_daily WHERE phrase<>? "
                    "GROUP BY phrase HAVING SUM(cnt)<=2 AND MAX(day)<?",
                    (ROLLUP_KEY, cut),
                )
                conn.execute("DELETE FROM temp._prune WHERE phrase IN (SELECT head FROM candidates)")
                conn.execute(
                    "INSERT INTO phrase_daily(phrase,day,cnt,videos) "
                    "SELECT ?, day, SUM(cnt), 0 FROM phrase_daily WHERE phrase IN (SELECT phrase FROM temp._prune) GROUP BY day "
                    "ON CONFLICT(phrase,day) DO UPDATE SET cnt=cnt+excluded.cnt",
                    (ROLLUP_KEY,),
                )
                res.daily_singletons = conn.execute(
                    "DELETE FROM phrase_daily WHERE phrase IN (SELECT phrase FROM temp._prune)"
                ).rowcount
                conn.execute("DROP TABLE temp._prune")

        mode = int(conn.execute("PRAGMA auto_vacuum").fetchone()[0])
        if mode == 2:
            before = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
            conn.execute("PRAGMA incremental_vacuum")
            after = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
            res.freed_pages = before - after
    except Exception as exc:
        res.error = str(exc)
    return res


def rebuild_phonetic_cache(conn: sqlite3.Connection) -> PhoneticRebuildResult:
    """Rebuild compiled_readings and candidates.phonetic_key using py:pypinyin in one transaction."""
    memes_updated = 0
    candidates_updated = 0
    now = now_iso()
    with tx(conn):
        meme_rows = conn.execute("SELECT id, matcher FROM memes WHERE matcher IS NOT NULL").fetchall()
        for row in meme_rows:
            try:
                spec = parse_matcher_spec(json.loads(str(row["matcher"])))
                validate_and_compile(spec)
                conn.execute(
                    "UPDATE memes SET matcher=?, updated_at=? WHERE id=?",
                    (json.dumps(spec.to_dict(), ensure_ascii=False), now, str(row["id"])),
                )
                memes_updated += 1
            except Exception:
                continue

        cand_rows = conn.execute("SELECT cid, head FROM candidates").fetchall()
        for row in cand_rows:
            key = tone_stripped_key(str(row["head"]))
            conn.execute(
                "UPDATE candidates SET phonetic_key=? WHERE cid=?",
                (key, str(row["cid"])),
            )
            candidates_updated += 1

        kv_set(conn, "phonetic_engine", PHONETIC_ENGINE)

    return PhoneticRebuildResult(
        engine=PHONETIC_ENGINE,
        memes_updated=memes_updated,
        candidates_updated=candidates_updated,
    )
