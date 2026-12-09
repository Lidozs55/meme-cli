"""Monotonic atomic ID allocation (c_NNNN / m_NNNN)."""

from __future__ import annotations

import sqlite3
from typing import Literal


def next_id(conn: sqlite3.Connection, kind: Literal["c", "m"]) -> str:
    row = conn.execute(
        "INSERT INTO kv_meta(key,value) VALUES(?,'1') "
        "ON CONFLICT(key) DO UPDATE SET value=CAST(CAST(kv_meta.value AS INTEGER)+1 AS TEXT) "
        "RETURNING value",
        (f"seq_{kind}",),
    ).fetchone()
    num = int(row["value"])
    return f"{kind}_{num:04d}"
