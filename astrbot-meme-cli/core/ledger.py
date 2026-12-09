"""Per-round daily aggregation ledger (round_bumps) for idempotent reruns and crash rollback."""

from __future__ import annotations

import sqlite3

_BUCKET_META: dict[str, tuple[str, str, bool]] = {
    "phrase": ("phrase_daily", "phrase", True),
    "skel": ("skel_daily", "skel", True),
    "hit": ("meme_hit_daily", "meme_id", False),
}


def record_bump(
    conn: sqlite3.Connection,
    round_id: int,
    bucket: str,
    key: str,
    day: str,
    cnt: int,
    videos: int = 0,
) -> None:
    """Apply delta against round_bumps ledger so rerunning the same round is idempotent."""
    table, col, has_videos = _BUCKET_META[bucket]
    composite = f"{key}\x00{day}"
    prev = conn.execute(
        "SELECT cnt, videos FROM round_bumps WHERE round_id=? AND bucket=? AND key=?",
        (round_id, bucket, composite),
    ).fetchone()
    prev_cnt = int(prev["cnt"]) if prev else 0
    prev_vid = int(prev["videos"]) if prev else 0
    dc = cnt - prev_cnt
    dv = videos - prev_vid
    if dc == 0 and dv == 0:
        return

    conn.execute(
        "INSERT INTO round_bumps(round_id,bucket,key,cnt,videos) VALUES(?,?,?,?,?) "
        "ON CONFLICT(round_id,bucket,key) DO UPDATE SET cnt=excluded.cnt, videos=excluded.videos",
        (round_id, bucket, composite, cnt, videos),
    )
    if has_videos:
        conn.execute(
            f"INSERT INTO {table}({col},day,cnt,videos) VALUES(?,?,?,?) "
            f"ON CONFLICT({col},day) DO UPDATE SET cnt=MAX(0,cnt+?), videos=MAX(0,videos+?)",
            (key, day, max(0, dc), max(0, dv), dc, dv),
        )
    else:
        conn.execute(
            f"INSERT INTO {table}({col},day,cnt) VALUES(?,?,?) "
            f"ON CONFLICT({col},day) DO UPDATE SET cnt=MAX(0,cnt+?)",
            (key, day, max(0, dc), dc),
        )


def rollback_round(conn: sqlite3.Connection, round_id: int) -> int:
    rows = conn.execute(
        "SELECT bucket, key, cnt, videos FROM round_bumps WHERE round_id=?",
        (round_id,),
    ).fetchall()
    for r in rows:
        bucket = str(r["bucket"])
        meta = _BUCKET_META.get(bucket)
        if meta is None:
            continue
        table, col, has_videos = meta
        raw_key = str(r["key"])
        if "\x00" not in raw_key:
            continue
        key, day = raw_key.rsplit("\x00", 1)
        cnt = int(r["cnt"])
        vid = int(r["videos"])
        if has_videos:
            conn.execute(
                f"UPDATE {table} SET cnt=MAX(0,cnt-?), videos=MAX(0,videos-?) WHERE {col}=? AND day=?",
                (cnt, vid, key, day),
            )
            conn.execute(f"DELETE FROM {table} WHERE {col}=? AND day=? AND cnt<=0 AND videos<=0", (key, day))
        else:
            conn.execute(
                f"UPDATE {table} SET cnt=MAX(0,cnt-?) WHERE {col}=? AND day=?",
                (cnt, key, day),
            )
            conn.execute(f"DELETE FROM {table} WHERE {col}=? AND day=? AND cnt<=0", (key, day))
    cur = conn.execute("DELETE FROM round_bumps WHERE round_id=?", (round_id,))
    return cur.rowcount
