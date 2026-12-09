"""Raw corpus lake access and group-chat message ingestion."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from .db import tx
from .models import now_iso, today_iso

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def comments_for_round(conn: sqlite3.Connection, round_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM lake_comments WHERE round_id=? ORDER BY ctime",
        (round_id,),
    ).fetchall()


def titles_for_round(conn: sqlite3.Connection, round_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT aid, title, pubdate FROM lake_videos "
        "WHERE round_id=? AND title != '' AND source NOT IN ('qq', 'chat')",
        (round_id,),
    ).fetchall()
    return [
        {"aid": int(r["aid"]), "title": str(r["title"]), "pubdate": int(r["pubdate"] or 0)}
        for r in rows
    ]


def up_mid_map(conn: sqlite3.Connection) -> dict[int, int]:
    rows = conn.execute("SELECT aid, up_mid FROM lake_videos").fetchall()
    return {int(r["aid"]): int(r["up_mid"] or 0) for r in rows}


def round_day(conn: sqlite3.Connection, round_id: int) -> str:
    row = conn.execute("SELECT started_at FROM surf_runs WHERE round_id=?", (round_id,)).fetchone()
    if row is not None:
        at = str(row["started_at"] or "")
        if _DATE_RE.match(at):
            return at[:10]
    return today_iso()


def reap_lake(conn: sqlite3.Connection, current_round: int, retention_rounds: int) -> int:
    if retention_rounds <= 0:
        return 0
    cut = max(current_round - retention_rounds, 0)
    cur = conn.execute("DELETE FROM lake_comments WHERE round_id>0 AND round_id<=?", (cut,))
    conn.execute("DELETE FROM lake_videos WHERE round_id>0 AND round_id<=?", (cut,))
    conn.execute("DELETE FROM lake_comment_images WHERE round_id>0 AND round_id<=?", (cut,))
    return cur.rowcount


def make_rng(seed: int) -> Callable[[], float]:
    """Deterministic mulberry32 PRNG matching TS makeRng()."""
    state = [seed & 0xFFFFFFFF]

    def _next() -> float:
        state[0] = (state[0] + 0x6D2B79F5) & 0xFFFFFFFF
        t = state[0]
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t = (t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0

    return _next


def random_negative_comments(
    conn: sqlite3.Connection,
    n: int,
    exclude_like: Sequence[str],
    seed: int | None = None,
) -> list[str]:
    total = int(conn.execute("SELECT COUNT(*) AS c FROM lake_comments").fetchone()["c"])
    if total == 0:
        return []
    rnd = make_rng(42 if seed is None else seed)
    msgs: list[str] = []
    seen_rp: set[int] = set()
    tried = 0
    limit = n * 10 + 200
    while len(msgs) < n and tried < limit:
        tried += 1
        offset = int(rnd() * total)
        row = conn.execute(
            "SELECT rpid, message FROM lake_comments LIMIT 1 OFFSET ?",
            (offset,),
        ).fetchone()
        if row is None:
            continue
        rpid = int(row["rpid"])
        if rpid in seen_rp:
            continue
        seen_rp.add(rpid)
        msg = str(row["message"])
        if not any(t and t in msg for t in exclude_like):
            msgs.append(msg)
    return msgs


def qq_synthetic_id(key: str) -> int:
    """FNV-1a 64-bit hash low 52 bits negated — bit-identical to TS qqSyntheticId()."""
    h = 0xCBF29CE484222325
    for byte in key.encode("utf-8"):
        h ^= byte
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return -((h & 0xFFFFFFFFFFFFF) + 1)


@dataclass(slots=True)
class IngestGroupMessage:
    msg_id: str
    group: str
    sender: str
    content: str
    group_name: str | None = None
    sender_name: str | None = None
    ts_ms: int | None = None


def ingest_group_messages(
    conn: sqlite3.Connection,
    msgs: Sequence[IngestGroupMessage],
    source: str = "chat",
) -> dict[str, int]:
    """Ingest group chat messages directly into SQLite lake (round_id=0 until claimed by surf)."""
    inserted = 0
    duplicates = 0
    now = now_iso()
    with tx(conn):
        for m in msgs:
            if not m.msg_id or not m.group or not m.content.strip():
                continue
            aid = qq_synthetic_id(m.group)
            conn.execute(
                "INSERT OR IGNORE INTO lake_videos"
                "(aid,bvid,title,rid,up_mid,up_name,pubdate,reply_count,fetched_at,source,round_id) "
                "VALUES(?,?,?,0,0,NULL,0,0,?,?,0)",
                (aid, None, m.group_name or m.group, now, source),
            )
            ts_sec = int((m.ts_ms if m.ts_ms is not None else int(time.time() * 1000)) // 1000)
            cur = conn.execute(
                "INSERT OR IGNORE INTO lake_comments"
                "(rpid,oid,root,parent,mid,message,ctime,likes,fetched_at,round_id) "
                "VALUES(?,?,0,0,?,?,?,0,?,0)",
                (qq_synthetic_id(m.msg_id), aid, qq_synthetic_id(m.sender), m.content, ts_sec, now),
            )
            if cur.rowcount > 0:
                inserted += 1
            else:
                duplicates += 1
    return {"inserted": inserted, "duplicates": duplicates}


def claim_pending_ingest(conn: sqlite3.Connection, round_id: int) -> int:
    cur = conn.execute("UPDATE lake_comments SET round_id=? WHERE round_id=0", (round_id,))
    conn.execute(
        "UPDATE lake_videos SET round_id=? WHERE round_id=0 AND source IN ('qq', 'chat')",
        (round_id,),
    )
    return cur.rowcount
