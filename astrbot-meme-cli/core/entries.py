"""Meme entries CRUD + FTS5 synchronization + vector anchor persistence."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence

from .db import kv_get, kv_set
from .models import (
    Birth,
    Card,
    DriftEntry,
    Lineage,
    Meme,
    MemeStats,
    now_iso,
    parse_matcher_spec,
)
from .tokenize import segment
from .version import PHONETIC_ENGINE


@dataclass(slots=True)
class VectorAnchor:
    idx: int
    text: str
    dim: int
    vec: bytes


def _fts_doc(meme: Meme) -> tuple[str, str, str, str]:
    def _seg(s: str) -> str:
        return " ".join(segment(s)) if s else ""

    return (
        _seg(meme.name),
        _seg(" ".join(meme.aliases)),
        _seg(meme.card.gist or ""),
        _seg(" ".join([*meme.examples, *meme.card.usage])),
    )


def _sync_fts(conn: sqlite3.Connection, meme: Meme) -> None:
    conn.execute("DELETE FROM memes_fts WHERE meme_id=?", (meme.id,))
    name, aliases, gist, examples = _fts_doc(meme)
    conn.execute(
        "INSERT INTO memes_fts(meme_id, name, aliases, gist, examples) VALUES(?,?,?,?,?)",
        (meme.id, name, aliases, gist, examples),
    )


def from_row(row: sqlite3.Row) -> Meme:
    matcher_raw = row["matcher"]
    matcher = parse_matcher_spec(json.loads(matcher_raw)) if matcher_raw else None
    drift_raw = json.loads(row["drift"] or "[]")
    return Meme(
        id=str(row["id"]),
        name=str(row["name"]),
        aliases=json.loads(row["aliases"] or "[]"),
        meme_class=str(row["class"]),
        lineage=Lineage.from_dict(json.loads(row["lineage"] or "{}")),
        platform=json.loads(row["platform"] or "[]"),
        state=str(row["state"]),
        birth=Birth.from_dict(json.loads(row["birth"] or "{}")),
        matcher=matcher,
        card=Card.from_dict(json.loads(row["card"] or "{}")),
        examples=json.loads(row["examples"] or "[]"),
        drift=[DriftEntry.from_dict(d) for d in drift_raw],
        stats=MemeStats.from_dict(json.loads(row["stats"] or "{}")),
        wild_rounds=[int(x) for x in json.loads(row["wild_rounds"] or "[]")],
        revived_pending=int(row["revived_pending"] or 0),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def get(conn: sqlite3.Connection, mid: str) -> Meme | None:
    row = conn.execute("SELECT * FROM memes WHERE id=?", (mid,)).fetchone()
    return from_row(row) if row is not None else None


def resolve(conn: sqlite3.Connection, ref: str) -> Meme | None:
    direct = get(conn, ref)
    if direct is not None:
        return direct
    esc = ref.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    row = conn.execute(
        "SELECT id FROM memes WHERE name=? OR aliases LIKE ? ESCAPE '\\' "
        "ORDER BY state!='tombstone', id LIMIT 1",
        (ref, f'%"{esc}"%'),
    ).fetchone()
    return get(conn, str(row["id"])) if row is not None else None


def all_memes(conn: sqlite3.Connection, states: Sequence[str] | None = None) -> list[Meme]:
    if states:
        placeholders = ",".join("?" for _ in states)
        rows = conn.execute(
            f"SELECT * FROM memes WHERE state IN ({placeholders}) ORDER BY id",
            tuple(states),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM memes ORDER BY id").fetchall()
    return [from_row(r) for r in rows]


def save(
    conn: sqlite3.Connection,
    meme: Meme,
    vectors: list[VectorAnchor] | None = None,
) -> None:
    meme.updated_at = now_iso()
    if kv_get(conn, "phonetic_engine") is None:
        kv_set(conn, "phonetic_engine", PHONETIC_ENGINE)
    conn.execute(
        "INSERT INTO memes(id,name,aliases,class,lineage,platform,state,birth,matcher,card,"
        "examples,drift,stats,wild_rounds,revived_pending,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name, aliases=excluded.aliases,"
        "class=excluded.class, lineage=excluded.lineage, platform=excluded.platform,"
        "state=excluded.state, birth=excluded.birth, matcher=excluded.matcher,"
        "card=excluded.card, examples=excluded.examples, drift=excluded.drift,"
        "stats=excluded.stats, wild_rounds=excluded.wild_rounds,"
        "revived_pending=excluded.revived_pending, updated_at=excluded.updated_at",
        (
            meme.id,
            meme.name,
            json.dumps(meme.aliases, ensure_ascii=False),
            meme.meme_class,
            json.dumps(meme.lineage.to_dict(), ensure_ascii=False),
            json.dumps(meme.platform, ensure_ascii=False),
            meme.state,
            json.dumps(meme.birth.to_dict(), ensure_ascii=False),
            None if meme.matcher is None else json.dumps(meme.matcher.to_dict(), ensure_ascii=False),
            json.dumps(meme.card.to_dict(), ensure_ascii=False),
            json.dumps(meme.examples, ensure_ascii=False),
            json.dumps([d.to_dict() for d in meme.drift], ensure_ascii=False),
            json.dumps(meme.stats.to_dict(), ensure_ascii=False),
            json.dumps(meme.wild_rounds),
            meme.revived_pending,
            meme.created_at,
            meme.updated_at,
        ),
    )
    _sync_fts(conn, meme)
    if vectors is not None:
        conn.execute("DELETE FROM meme_vectors WHERE meme_id=?", (meme.id,))
        for v in vectors:
            conn.execute(
                "INSERT OR REPLACE INTO meme_vectors(meme_id,idx,text,dim,vec) VALUES(?,?,?,?,?)",
                (meme.id, v.idx, v.text, v.dim, v.vec),
            )


def daily_series(conn: sqlite3.Connection, meme_id: str, days: int) -> list[int]:
    today = datetime.now().date()
    start = today - timedelta(days=days - 1)
    cutoff = start.isoformat()
    rows = conn.execute(
        "SELECT day, cnt FROM meme_hit_daily WHERE meme_id=? AND day>=?",
        (meme_id, cutoff),
    ).fetchall()
    by_day = {str(r["day"]): int(r["cnt"]) for r in rows}
    out: list[int] = []
    cur = start
    while cur <= today:
        out.append(by_day.get(cur.isoformat(), 0))
        cur += timedelta(days=1)
    return out


def confirm_revival(conn: sqlite3.Connection, meme: Meme, level: str) -> Meme:
    if not meme.revived_pending or level == "brief":
        return meme
    meme.revived_pending = 2 if meme.revived_pending == 1 else 0
    save(conn, meme)
    return meme
