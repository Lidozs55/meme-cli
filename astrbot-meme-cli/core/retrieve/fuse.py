"""Hybrid search combining FTS5 BM25 and optional vector similarity via RRF."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ..entries import get as get_meme
from ..match.pipeline import vector_nearest
from ..match.vector import Embedder, get_embedder
from ..models import Meme
from .fts import search_fts


@dataclass(slots=True)
class SearchResult:
    meme: Meme
    score: float
    brief: str


def _brief_of(m: Meme) -> str:
    aggression = m.card.aggression or "-"
    return f"{m.id} {m.name} | {m.meme_class}梗 | {m.card.gist} | 攻击性{aggression} | {m.state}"


def hybrid_search(
    conn: sqlite3.Connection,
    query: str,
    top: int = 8,
    rrf_k: int = 60,
    include_archived: bool = False,
    embedder: Embedder | None = None,
) -> list[SearchResult]:
    bm = search_fts(conn, query, top * 2)
    emb = embedder or get_embedder()
    vec = vector_nearest(conn, query, emb, top * 2) if emb.available else []

    scores: dict[str, float] = {}
    for rank, (mid, _) in enumerate(bm):
        scores[mid] = scores.get(mid, 0.0) + 1.0 / (rrf_k + rank + 1)
    for rank, (mid, _) in enumerate(vec):
        scores[mid] = scores.get(mid, 0.0) + 1.0 / (rrf_k + rank + 1)

    weighted: list[tuple[float, str, Meme]] = []
    for mid, fused in scores.items():
        m = get_meme(conn, mid)
        if m is None:
            continue
        if m.state == "tombstone" and not include_archived:
            continue
        w = 0.5 if m.state == "fading" else 1.0
        weighted.append((fused * w, mid, m))

    weighted.sort(key=lambda item: (-item[0], item[1]))
    out: list[SearchResult] = []
    for score, _, m in weighted[:top]:
        out.append(SearchResult(meme=m, score=round(score, 5), brief=_brief_of(m)))
    return out
