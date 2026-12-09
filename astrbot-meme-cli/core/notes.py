"""Operator private notes (low-trust scratchpad, never enters matcher/card)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .models import now_iso


@dataclass(slots=True)
class Note:
    id: int
    meme_id: str | None
    head: str | None
    content: str
    created_at: str
    updated_at: str


def add(
    conn: sqlite3.Connection,
    content: str,
    meme_id: str | None = None,
    head: str | None = None,
) -> int:
    ts = now_iso()
    cur = conn.execute(
        "INSERT INTO notes(meme_id,head,content,created_at,updated_at) VALUES(?,?,?,?,?)",
        (meme_id, head, content, ts, ts),
    )
    return int(cur.lastrowid or 0)


def update(conn: sqlite3.Connection, note_id: int, content: str) -> bool:
    cur = conn.execute(
        "UPDATE notes SET content=?, updated_at=? WHERE id=?",
        (content, now_iso(), note_id),
    )
    return cur.rowcount > 0


def remove(conn: sqlite3.Connection, note_id: int) -> bool:
    cur = conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
    return cur.rowcount > 0


def get(conn: sqlite3.Connection, note_id: int) -> Note | None:
    r = conn.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
    if r is None:
        return None
    return Note(
        id=int(r["id"]),
        meme_id=r["meme_id"],
        head=r["head"],
        content=str(r["content"]),
        created_at=str(r["created_at"]),
        updated_at=str(r["updated_at"]),
    )


def list_notes(conn: sqlite3.Connection, meme_id: str | None = None) -> list[Note]:
    if meme_id is not None:
        rows = conn.execute("SELECT * FROM notes WHERE meme_id=? ORDER BY id", (meme_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM notes ORDER BY id").fetchall()
    return [
        Note(
            id=int(r["id"]),
            meme_id=r["meme_id"],
            head=r["head"],
            content=str(r["content"]),
            created_at=str(r["created_at"]),
            updated_at=str(r["updated_at"]),
        )
        for r in rows
    ]


def dedupe(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        "SELECT id, COALESCE(meme_id,'') || '|' || COALESCE(head,'') || '|' || content AS k "
        "FROM notes ORDER BY id"
    ).fetchall()
    seen: set[str] = set()
    removed = 0
    for r in rows:
        k = str(r["k"])
        if k in seen:
            conn.execute("DELETE FROM notes WHERE id=?", (int(r["id"]),))
            removed += 1
        else:
            seen.add(k)
    return removed
