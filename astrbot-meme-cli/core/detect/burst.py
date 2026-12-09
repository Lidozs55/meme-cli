"""Kleinberg burst automaton (KDD 2002) over daily phrase/skeleton counts."""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta

_LEVELS = 3
_GAMMA = 1.0
_MIN_DAYS = 3
_TRANSITION_SCALE = 3.0


def _daily_series(conn: sqlite3.Connection, table: str, key: str) -> list[int]:
    col = "phrase" if table == "phrase_daily" else "skel"
    rows = conn.execute(
        f"SELECT day, cnt FROM {table} WHERE {col}=? ORDER BY day",
        (key,),
    ).fetchall()
    if not rows:
        return []
    by_day = {str(r["day"]): int(r["cnt"]) for r in rows}
    start = datetime.strptime(str(rows[0]["day"]), "%Y-%m-%d").date()
    end = datetime.strptime(str(rows[-1]["day"]), "%Y-%m-%d").date()
    series: list[int] = []
    cur = start
    while cur <= end and len(series) <= 400:
        series.append(by_day.get(cur.isoformat(), 0))
        cur += timedelta(days=1)
    return series


def burst_level(conn: sqlite3.Connection, table: str, key: str) -> tuple[int | None, int]:
    """Return (burst_level, active_days) matching TS burstLevel()."""
    series = _daily_series(conn, table, key)
    active_days = sum(1 for x in series if x > 0)
    if len(series) < _MIN_DAYS or active_days == 0:
        return None, active_days
    total = sum(series)
    base_rate = max(total / len(series), 0.2)
    rates = [base_rate * (2.0 ** (_GAMMA * i)) for i in range(_LEVELS)]
    n = len(series)
    cost = [[rates[s] - series[t] * math.log(rates[s]) for s in range(_LEVELS)] for t in range(n)]
    neg_inf = -1e18
    dp = [[neg_inf] * _LEVELS for _ in range(n)]
    for s in range(_LEVELS):
        dp[0][s] = cost[0][s]
    for t in range(1, n):
        for s in range(_LEVELS):
            best = neg_inf
            for p in range(_LEVELS):
                c = dp[t - 1][p] + (0.0 if p == s else _TRANSITION_SCALE) + cost[t][s]
                if c > best:
                    best = c
            dp[t][s] = best
    end_state = max(range(_LEVELS), key=lambda s: dp[n - 1][s])
    return end_state, active_days
