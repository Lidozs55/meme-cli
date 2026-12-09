"""Candidate queue persistence across surf rounds."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Sequence

from .ids import next_id
from .models import Candidate, RelatedRef, UsageSample, now_iso, today_iso


@dataclass(slots=True)
class VideoPair:
    aid: int
    up_mid: int


def from_row(row: sqlite3.Row) -> Candidate:
    usages_raw = json.loads(row["evidence_usages"] or "[]")
    related_raw = json.loads(row["related"] or "[]")
    return Candidate(
        cid=str(row["cid"]),
        head=str(row["head"]),
        kind_guess=str(row["kind_guess"]),
        channel=str(row["channel"]),
        state=str(row["state"]),
        z_score=float(row["z_score"]) if row["z_score"] is not None else None,
        distinct_videos=int(row["distinct_videos"] or 0),
        distinct_ups=int(row["distinct_ups"] or 0),
        first_seen=str(row["first_seen"]),
        last_seen=str(row["last_seen"]),
        surfs_seen=int(row["surfs_seen"] or 0),
        last_round=int(row["last_round"] or 0),
        triggered_at=row["triggered_at"],
        rejected_at=row["rejected_at"],
        reject_reason=row["reject_reason"],
        evidence_usages=[UsageSample.from_dict(u) for u in usages_raw],
        related=[RelatedRef.from_dict(r) for r in related_raw],
        phonetic_key=row["phonetic_key"],
        provenance=str(row["provenance"] or "bilibili"),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def save(conn: sqlite3.Connection, cand: Candidate) -> None:
    conn.execute(
        "UPDATE candidates SET kind_guess=?, state=?, z_score=?, distinct_videos=?, distinct_ups=?,"
        "first_seen=?, last_seen=?, surfs_seen=?, last_round=?, triggered_at=?, rejected_at=?,"
        "reject_reason=?, evidence_usages=?, related=?, phonetic_key=?, updated_at=? WHERE cid=?",
        (
            cand.kind_guess,
            cand.state,
            cand.z_score,
            cand.distinct_videos,
            cand.distinct_ups,
            cand.first_seen,
            cand.last_seen,
            cand.surfs_seen,
            cand.last_round,
            cand.triggered_at,
            cand.rejected_at,
            cand.reject_reason,
            json.dumps([u.to_dict() for u in cand.evidence_usages], ensure_ascii=False),
            json.dumps([r.to_dict() for r in cand.related], ensure_ascii=False),
            cand.phonetic_key,
            cand.updated_at,
            cand.cid,
        ),
    )


def upsert_from_signal(
    conn: sqlite3.Connection,
    head: str,
    channel: str,
    kind_guess: str,
    usages: Sequence[UsageSample],
    video_pairs: Sequence[VideoPair],
    round_id: int = 0,
    provenance: str = "bilibili",
) -> Candidate:
    row = conn.execute(
        "SELECT * FROM candidates WHERE head=? AND channel=?",
        (head, channel),
    ).fetchone()
    ts = now_iso()
    if row is None:
        cid = next_id(conn, "c")
        conn.execute(
            "INSERT INTO candidates(cid,head,kind_guess,channel,state,first_seen,last_seen,"
            "evidence_usages,related,provenance,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, head, kind_guess, channel, "pending", ts, ts, "[]", "[]", provenance, ts, ts),
        )
        row = conn.execute("SELECT * FROM candidates WHERE cid=?", (cid,)).fetchone()
    elif row["state"] == "rejected":
        conn.execute(
            "UPDATE candidates SET state='pending', rejected_at=NULL, reject_reason=NULL, updated_at=? WHERE cid=?",
            (ts, row["cid"]),
        )
        row = conn.execute("SELECT * FROM candidates WHERE cid=?", (row["cid"],)).fetchone()

    cand = from_row(row)
    if cand.kind_guess == "word" and kind_guess == "interaction":
        cand.kind_guess = "interaction"

    uniq: dict[str, UsageSample] = {}
    for u in [*cand.evidence_usages, *usages]:
        uniq[f"{u.text}\x00{u.rpid}"] = u
    cand.evidence_usages = list(uniq.values())[-40:]

    for vp in video_pairs:
        conn.execute(
            "INSERT OR IGNORE INTO cand_video(cid,aid,up_mid,ts) VALUES(?,?,?,?)",
            (cand.cid, vp.aid, vp.up_mid, ts),
        )
    cnt = int(conn.execute("SELECT COUNT(*) AS c FROM cand_video WHERE cid=?", (cand.cid,)).fetchone()["c"])
    if cnt > 500:
        conn.execute(
            "DELETE FROM cand_video WHERE cid=? AND aid NOT IN "
            "(SELECT aid FROM cand_video WHERE cid=? ORDER BY ts DESC LIMIT 500)",
            (cand.cid, cand.cid),
        )
    stats = conn.execute(
        "SELECT COUNT(DISTINCT aid) AS v, COUNT(DISTINCT up_mid) AS u FROM cand_video WHERE cid=?",
        (cand.cid,),
    ).fetchone()
    cand.distinct_videos = int(stats["v"] or 0)
    cand.distinct_ups = int(stats["u"] or 0)
    cand.last_seen = ts
    cand.updated_at = ts
    if round_id:
        if cand.last_round != round_id:
            cand.surfs_seen += 1
        cand.last_round = round_id
    else:
        cand.surfs_seen += 1
    save(conn, cand)
    return cand


def get(conn: sqlite3.Connection, cid: str) -> Candidate | None:
    row = conn.execute("SELECT * FROM candidates WHERE cid=?", (cid,)).fetchone()
    return from_row(row) if row is not None else None


def by_head(conn: sqlite3.Connection, head: str) -> Candidate | None:
    row = conn.execute(
        "SELECT * FROM candidates WHERE head=? AND state IN ('pending','triggered') "
        "ORDER BY CASE state WHEN 'triggered' THEN 0 ELSE 1 END, distinct_videos DESC LIMIT 1",
        (head,),
    ).fetchone()
    return from_row(row) if row is not None else None


def all_active(conn: sqlite3.Connection) -> list[Candidate]:
    rows = conn.execute(
        "SELECT * FROM candidates WHERE state IN ('pending','triggered') "
        "ORDER BY CASE state WHEN 'triggered' THEN 0 ELSE 1 END, distinct_videos DESC, cid"
    ).fetchall()
    return [from_row(r) for r in rows]


def list_triggered(conn: sqlite3.Connection) -> list[Candidate]:
    rows = conn.execute(
        "SELECT * FROM candidates WHERE state='triggered' "
        "ORDER BY COALESCE(z_score, 0) DESC, distinct_videos DESC, cid"
    ).fetchall()
    return [from_row(r) for r in rows]


def mark_inducted(conn: sqlite3.Connection, cids: Sequence[str]) -> int:
    ts = now_iso()
    updated = 0
    for cid in cids:
        cur = conn.execute(
            "UPDATE candidates SET state='inducted', updated_at=? WHERE cid=? AND state IN ('pending','triggered')",
            (ts, cid),
        )
        updated += cur.rowcount
    return updated
