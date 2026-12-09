"""Audit log recording and retrieval."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from .models import now_iso


@dataclass(slots=True)
class AuditEntry:
    seq: int
    action: str
    source: str
    payload: Any
    ts: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "action": self.action,
            "source": self.source,
            "payload": self.payload,
            "ts": self.ts,
        }


def record(
    conn: sqlite3.Connection,
    meme_id: str,
    action: str,
    source: str,
    payload: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO audit_log(meme_id, action, source, payload, ts) VALUES(?,?,?,?,?)",
        (meme_id, action, source, json.dumps(payload, ensure_ascii=False), now_iso()),
    )


def for_meme(conn: sqlite3.Connection, meme_id: str) -> list[AuditEntry]:
    rows = conn.execute(
        "SELECT seq, action, source, payload, ts FROM audit_log WHERE meme_id=? ORDER BY seq",
        (meme_id,),
    ).fetchall()
    return [
        AuditEntry(
            seq=int(r["seq"]),
            action=str(r["action"]),
            source=str(r["source"]),
            payload=json.loads(r["payload"]),
            ts=str(r["ts"]),
        )
        for r in rows
    ]
