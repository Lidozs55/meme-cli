"""Surf round orchestration, single-flight lock, stale round recovery, check, ban, and allow."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .. import candidates as cand_mod
from .. import entries as entry_mod
from .. import notes as notes_mod
from ..db import kv_get, kv_set, tx
from ..detect.evidence import ban_key
from ..detect.signals import SignalsResult, update_signals
from ..errors import MemeError, candidate_not_found
from ..fetch.sampler import FetchResult, run_fetch
from ..lake import claim_pending_ingest, reap_lake
from ..ledger import record_bump, rollback_round
from ..maintenance import prune_storage
from ..match.pipeline import PhoneticOptions, load_matchers, scan_texts
from ..models import now_iso, today_iso
from .present import format_check_report

_SURF_LOCK_STALE_SEC = 2 * 3600


def _string_list(conn: sqlite3.Connection, key: str) -> list[str]:
    try:
        val = json.loads(kv_get(conn, key, "[]") or "[]")
        return [x for x in val if isinstance(x, str)] if isinstance(val, list) else []
    except Exception:
        return []


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _acquire_surf_lock(conn: sqlite3.Connection) -> None:
    raw = kv_get(conn, "surf_lock")
    if raw:
        try:
            lock = json.loads(raw)
            pid = int(lock.get("pid", -1))
            acq = datetime.fromisoformat(str(lock.get("acquired_at", "")))
            age = (datetime.now() - acq).total_seconds()
            if pid > 0 and _pid_alive(pid) and age < _SURF_LOCK_STALE_SEC:
                raise MemeError(
                    "MEME_SURF_BUSY",
                    f"另一轮 surf 正在进行（pid={pid}，已运行 {round(age / 60)} 分钟）",
                    "等当前 surf 结束再试；确认进程已死可等锁自动过期（≤2 小时）。",
                )
        except MemeError:
            raise
        except Exception:
            pass

    mine = json.dumps({"pid": os.getpid(), "acquired_at": now_iso()})
    cur = conn.execute(
        "INSERT INTO kv_meta(key,value) VALUES('surf_lock',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE kv_meta.value=?",
        (mine, raw or ""),
    )
    if cur.rowcount == 0:
        raise MemeError("MEME_SURF_BUSY", "另一轮 surf 刚刚取得锁", "稍后重试；同一库同时只允许一轮 surf。")


def _release_surf_lock(conn: sqlite3.Connection) -> None:
    try:
        lock = json.loads(kv_get(conn, "surf_lock", "{}") or "{}")
        if lock.get("pid") == os.getpid():
            conn.execute("DELETE FROM kv_meta WHERE key='surf_lock'")
    except Exception:
        pass


def _recover_stale_rounds(conn: sqlite3.Connection) -> list[int]:
    stale = conn.execute("SELECT round_id FROM surf_runs WHERE status='running' ORDER BY round_id").fetchall()
    recovered: list[int] = []
    for r in stale:
        rid = int(r["round_id"])
        with tx(conn):
            rollback_round(conn, rid)
            conn.execute("UPDATE lake_comments SET round_id=0 WHERE round_id=?", (rid,))
            conn.execute("UPDATE lake_comment_images SET round_id=0 WHERE round_id=?", (rid,))
            conn.execute("UPDATE surf_runs SET status='failed', finished_at=? WHERE round_id=?", (now_iso(), rid))
            if int(kv_get(conn, "signals_done_round", "0") or 0) == rid:
                conn.execute("DELETE FROM kv_meta WHERE key='signals_done_round'")
        recovered.append(rid)
    return recovered


def handle_ban(conn: sqlite3.Connection, words: list[str]) -> list[str]:
    banned = list(dict.fromkeys(ban_key(w) for w in words if ban_key(w)))
    if not banned:
        raise MemeError("MEME_HEAD_INVALID", "ban 至少需要一个非空词头", "传入要封禁的精确词头。")
    with tx(conn):
        bans = list(dict.fromkeys([*(ban_key(w) for w in _string_list(conn, "generic_auto")), *banned]))
        exemptions = [ban_key(w) for w in _string_list(conn, "generic_allow") if ban_key(w) not in banned]
        kv_set(conn, "generic_auto", json.dumps(bans, ensure_ascii=False))
        kv_set(conn, "generic_allow", json.dumps(exemptions, ensure_ascii=False))
        ts = now_iso()
        for cand in cand_mod.all_active(conn):
            if ban_key(cand.head) in banned:
                conn.execute(
                    "UPDATE candidates SET state='rejected', rejected_at=?, reject_reason='banned', updated_at=? WHERE cid=?",
                    (ts, ts, cand.cid),
                )
    return banned


def handle_allow(conn: sqlite3.Connection, words: list[str]) -> list[str]:
    allowed = list(dict.fromkeys(ban_key(w) for w in words if ban_key(w)))
    if not allowed:
        raise MemeError("MEME_HEAD_INVALID", "allow 至少需要一个非空词头", "传入要解除封禁的精确词头。")
    with tx(conn):
        bans = [ban_key(w) for w in _string_list(conn, "generic_auto") if ban_key(w) not in allowed]
        exemptions = list(dict.fromkeys([*(ban_key(w) for w in _string_list(conn, "generic_allow")), *allowed]))
        kv_set(conn, "generic_auto", json.dumps(bans, ensure_ascii=False))
        kv_set(conn, "generic_allow", json.dumps(exemptions, ensure_ascii=False))
        rows = conn.execute(
            "SELECT cid, head FROM candidates WHERE state='rejected' AND reject_reason='banned'"
        ).fetchall()
        ts = now_iso()
        for r in rows:
            if ban_key(str(r["head"])) in allowed:
                conn.execute(
                    "UPDATE candidates SET state='pending', rejected_at=NULL, reject_reason=NULL, updated_at=? WHERE cid=?",
                    (ts, str(r["cid"])),
                )
    return allowed


def handle_check(
    conn: sqlite3.Connection,
    focus_cid: str | None = None,
    page: int = 1,
    page_size: int = 15,
) -> tuple[str, dict[str, Any]]:
    """Read-only inspection of current candidate window (zero DB writes)."""
    if focus_cid:
        cand = cand_mod.get(conn, focus_cid)
        if cand is None:
            raise candidate_not_found(focus_cid)
        text = format_check_report([], focus=cand)
        return text, {"focus": cand.cid, "head": cand.head, "state": cand.state}
    active = cand_mod.all_active(conn)
    text = format_check_report(active, page=page, page_size=page_size)
    return text, {
        "total": len(active),
        "triggered": sum(1 for c in active if c.state == "triggered"),
        "page": page,
    }


def _wild_recheck(
    conn: sqlite3.Connection,
    round_id: int,
    phonetic_strength: float | None = None,
) -> int:
    day = today_iso()
    matchers = load_matchers(conn, PhoneticOptions(config=phonetic_strength))
    rows = conn.execute("SELECT rpid, message, parent FROM lake_comments WHERE round_id=?", (round_id,)).fetchall()
    if not rows or not matchers:
        return 0
    msg_by_rpid = {int(r["rpid"]): str(r["message"]) for r in rows}
    items: list[tuple[str, list[str] | None]] = []
    for r in rows:
        msg = str(r["message"])
        parent_id = int(r["parent"] or 0)
        parent_msg = msg_by_rpid.get(parent_id) if parent_id else None
        ctx = [parent_msg, msg] if parent_msg else None
        items.append((msg, ctx))
    counts, _, _ = scan_texts(matchers, items)
    with tx(conn):
        for mid, cnt in counts.items():
            record_bump(conn, round_id, "hit", mid, day, cnt, 0)
            m = entry_mod.get(conn, mid)
            if m is None:
                continue
            m.stats.last_seen = day
            m.stats.last_matched_round = round_id
            if round_id not in m.wild_rounds:
                m.wild_rounds = [*m.wild_rounds[-29:], round_id]
            entry_mod.save(conn, m)
    return sum(counts.values())


@dataclass(slots=True)
class SurfSummary:
    round_id: int
    claimed_chat: int
    fetched: FetchResult
    signals: SignalsResult
    wild_hits: int
    report: str


async def run_surf(
    conn: sqlite3.Connection,
    no_fetch: bool = False,
    sessdata: str = "",
    max_videos: int = 12,
    retention_rounds: int = 0,
    phonetic_strength: float | None = None,
) -> SurfSummary:
    """Execute one full surf round with single-flight lock and crash recovery."""
    _acquire_surf_lock(conn)
    round_id = 0
    try:
        _recover_stale_rounds(conn)
        started = now_iso()
        with tx(conn):
            cur = conn.execute(
                "INSERT INTO surf_runs(started_at, status) VALUES(?, 'running')",
                (started,),
            )
            round_id = int(cur.lastrowid or 0)
            claimed = claim_pending_ingest(conn, round_id)

        fres = FetchResult()
        if not no_fetch:
            fres = await run_fetch(conn, round_id, sessdata=sessdata, max_videos=max_videos)

        sig = update_signals(conn, round_id)
        wild_hits = _wild_recheck(conn, round_id, phonetic_strength=phonetic_strength)
        notes_mod.dedupe(conn)
        if retention_rounds > 0:
            reap_lake(conn, round_id, retention_rounds)
        prune_storage(conn, round_id)

        with tx(conn):
            conn.execute(
                "UPDATE surf_runs SET fetched=?, new_videos=?, new_comments=?, degraded=?, "
                "status='completed', finished_at=? WHERE round_id=?",
                (
                    0 if no_fetch else 1,
                    fres.new_videos,
                    fres.new_comments,
                    1 if fres.degraded else 0,
                    now_iso(),
                    round_id,
                ),
            )
            kv_set(conn, "surf_round", str(round_id))
            kv_set(conn, "surf_hotwords", json.dumps(fres.hot_keywords, ensure_ascii=False))

        report_text, _ = handle_check(conn)
        header = (
            f"surf #{round_id} 完成：认领群聊 {claimed} 条"
            f"，B站新视频 {fres.new_videos} / 新评论 {fres.new_comments}"
            f"{'（已降级）' if fres.degraded else ''}"
            f"，新过门 {len(sig.triggered)} 条，野外命中 {wild_hits} 次。\n"
        )
        return SurfSummary(
            round_id=round_id,
            claimed_chat=claimed,
            fetched=fres,
            signals=sig,
            wild_hits=wild_hits,
            report=header + report_text,
        )
    except Exception:
        if round_id:
            try:
                with tx(conn):
                    rollback_round(conn, round_id)
                    conn.execute("UPDATE lake_comments SET round_id=0 WHERE round_id=?", (round_id,))
                    conn.execute("UPDATE surf_runs SET status='failed', finished_at=? WHERE round_id=?", (now_iso(), round_id))
            except Exception:
                pass
        raise
    finally:
        _release_surf_lock(conn)
