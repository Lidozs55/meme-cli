"""Signal aggregation, burst scoring, phonetic_key preprocessing, and trigger evaluation."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from .. import candidates as cand_mod
from .. import entries as entry_mod
from ..db import kv_get, kv_set, tx
from ..lake import comments_for_round, round_day, up_mid_map
from ..ledger import record_bump
from ..models import RelatedRef, now_iso
from ..phonetic.pinyin import tone_stripped_key
from ..phonetic.translit import TRANSLIT_MIN_SCORE, phrase_phonetic_key, transliteration_score
from .burst import burst_level
from .evidence import ban_key
from .extract import extract_round_candidates


@dataclass(slots=True)
class SignalsResult:
    extracted: int = 0
    upserted: int = 0
    triggered: list[str] = field(default_factory=list)
    demoted: list[str] = field(default_factory=list)


def _ban_set(conn: sqlite3.Connection) -> set[str]:
    try:
        bans = {ban_key(w) for w in json.loads(kv_get(conn, "generic_auto", "[]") or "[]") if isinstance(w, str)}
    except Exception:
        bans = set()
    try:
        allows = {ban_key(w) for w in json.loads(kv_get(conn, "generic_allow", "[]") or "[]") if isinstance(w, str)}
    except Exception:
        allows = set()
    return bans - allows


def _related_refs(
    conn: sqlite3.Connection,
    head: str,
    phonetic_key: str | None,
) -> list[RelatedRef]:
    refs: list[RelatedRef] = []
    seen: set[str] = set()
    for m in entry_mod.all_memes(conn):
        if m.name == head or head in m.aliases:
            refs.append(RelatedRef(id=m.id, type="same_form", score=1.0))
            seen.add(m.id)
            continue
        if phonetic_key:
            mk = tone_stripped_key(m.name)
            if mk and mk == phonetic_key and m.name != head:
                refs.append(RelatedRef(id=m.id, type="homophone", score=0.9))
                seen.add(m.id)
                continue
        ts = transliteration_score(head, m.name)
        if ts is not None and ts >= TRANSLIT_MIN_SCORE and m.id not in seen:
            refs.append(RelatedRef(id=m.id, type="transliteration", score=round(ts, 3)))
            seen.add(m.id)
    return refs[:5]


def update_signals(
    conn: sqlite3.Connection,
    round_id: int,
    min_videos: int = 2,
    min_count: int = 3,
) -> SignalsResult:
    """Process one round of lake comments into daily counts, burst levels, and candidate states."""
    res = SignalsResult()
    if kv_get(conn, "signals_done_round", "") == str(round_id):
        return res

    rows = [dict(r) for r in comments_for_round(conn, round_id)]
    day = round_day(conn, round_id)
    up_map = up_mid_map(conn)
    bans = _ban_set(conn)
    extracted = extract_round_candidates(rows, min_count=min_count, min_videos=min_videos)
    res.extracted = len(extracted)

    with tx(conn):
        for ec in extracted:
            if ban_key(ec.head) in bans:
                continue
            bucket = "skel" if ec.channel == "skeleton" else "phrase"
            record_bump(conn, round_id, bucket, ec.head, day, ec.count, len(ec.aids))
            vpairs = [cand_mod.VideoPair(aid=a, up_mid=up_map.get(a, 0)) for a in ec.aids]
            cand = cand_mod.upsert_from_signal(
                conn,
                head=ec.head,
                channel=ec.channel,
                kind_guess=ec.kind_guess,
                usages=ec.usages,
                video_pairs=vpairs,
                round_id=round_id,
            )
            if cand.phonetic_key is None:
                cand.phonetic_key = tone_stripped_key(cand.head) or phrase_phonetic_key(cand.head)
            cand.related = _related_refs(conn, cand.head, cand.phonetic_key)
            cand_mod.save(conn, cand)
            res.upserted += 1

        # Re-evaluate pending/triggered gate across all active candidates
        ts = now_iso()
        for cand in cand_mod.all_active(conn):
            table = "skel_daily" if cand.channel == "skeleton" else "phrase_daily"
            blevel, _ = burst_level(conn, table, cand.head)
            cand.z_score = float(blevel) if blevel is not None else None
            min_ev = 3 if cand.channel == "skeleton" else 2
            passes = (
                len(cand.evidence_usages) >= min_ev
                and cand.distinct_videos >= min_videos
                and (blevel is None or blevel >= 1 or cand.distinct_videos >= 3)
            )
            if passes and cand.state == "pending":
                cand.state = "triggered"
                cand.triggered_at = ts
                cand.updated_at = ts
                cand_mod.save(conn, cand)
                res.triggered.append(cand.cid)
            elif not passes and cand.state == "triggered":
                cand.state = "pending"
                cand.updated_at = ts
                cand_mod.save(conn, cand)
                res.demoted.append(cand.cid)

        kv_set(conn, "signals_done_round", str(round_id))

    return res
