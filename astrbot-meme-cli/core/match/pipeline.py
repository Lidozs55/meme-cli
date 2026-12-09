"""4-Tier matching pipeline with cross-engine phonetic cache guard."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from ..db import kv_get
from ..entries import all_memes, get as get_meme
from ..models import Constraints, Meme
from ..phonetic.cells import analyze
from ..version import PHONETIC_ENGINE
from .interaction import CompiledInteraction, compile_interaction, match_interaction
from .lexicon import check_constraints, find_terms
from .units import (
    CompiledPattern,
    UnitHit,
    compile_literal,
    compile_skeleton,
    phonetic_threshold,
    scan_pattern,
)
from .vector import Embedder, blob_to_vec, cosine, get_embedder

logger = logging.getLogger(__name__)

DEFAULT_PHONETIC_STRENGTH = 0.5
_warned_mismatch: set[int] = set()


def resolve_alpha(
    cli: float | None = None,
    entry: float | None = None,
    config: float | None = None,
) -> float:
    a = cli if cli is not None else (entry if entry is not None else (config if config is not None else DEFAULT_PHONETIC_STRENGTH))
    return min(1.0, max(0.0, float(a)))


@dataclass(slots=True)
class PhoneticOptions:
    cli: float | None = None
    config: float | None = None
    use_compiled_readings: bool = True


@dataclass(slots=True)
class MatchHit:
    meme_id: str
    name: str
    meme_class: str
    start: int
    end: int
    excerpt: str
    tier: int  # 1 literal | 2 phonetic | 3 interaction | 4 vector
    confidence: float
    method: str
    phonetic_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "meme_id": self.meme_id,
            "name": self.name,
            "class": self.meme_class,
            "start": self.start,
            "end": self.end,
            "excerpt": self.excerpt,
            "tier": self.tier,
            "confidence": self.confidence,
            "method": self.method,
        }
        if self.phonetic_score is not None:
            d["phonetic_score"] = self.phonetic_score
        return d


@dataclass(slots=True)
class _LexSet:
    terms: list[str]
    compiled: list[CompiledPattern]


class CompiledMatcher:
    def __init__(self, meme: Meme, opts: PhoneticOptions | None = None) -> None:
        opts = opts or PhoneticOptions()
        self.meme = meme
        spec = meme.matcher
        self.constraints = spec.constraints if spec is not None else None
        self.exclude_surface = list(spec.exclude_surface) if spec is not None else []
        self.alpha = resolve_alpha(opts.cli, spec.phonetic_strength if spec else None, opts.config)
        self.lex_sets: list[_LexSet] = []
        self.skeletons: list[CompiledPattern] = []
        self.interactions: list[CompiledInteraction] = []
        if spec is None:
            return
        precomputed = spec.compiled_readings if opts.use_compiled_readings else None
        for p in spec.patterns:
            if p.kind == "lex":
                terms = [t for t in p.terms if t and t.strip()]
                self.lex_sets.append(
                    _LexSet(
                        terms=terms,
                        compiled=[compile_literal(t, spec.phonetic, precomputed) for t in terms],
                    )
                )
            elif p.kind == "skeleton":
                self.skeletons.append(compile_skeleton(p.tokens, spec.phonetic, precomputed))
            elif p.kind == "interaction":
                self.interactions.append(compile_interaction(p, spec.phonetic, precomputed))

    def all_lex_terms(self) -> list[str]:
        return [t for s in self.lex_sets for t in s.terms]


def check_phonetic_engine_mismatch(conn: sqlite3.Connection) -> tuple[bool, str | None]:
    """Return (is_mismatch, db_engine). None db_engine means legacy DB (no mismatch)."""
    db_engine = kv_get(conn, "phonetic_engine")
    mismatch = db_engine is not None and db_engine != PHONETIC_ENGINE
    return mismatch, db_engine


def load_matchers(
    conn: sqlite3.Connection,
    phonetic: PhoneticOptions | None = None,
) -> list[CompiledMatcher]:
    opts = phonetic or PhoneticOptions()
    mismatch, db_engine = check_phonetic_engine_mismatch(conn)
    if mismatch:
        if id(conn) not in _warned_mismatch:
            _warned_mismatch.add(id(conn))
            logger.warning(
                "库内读音引擎为 %s（当前 %s），已忽略预计算 compiled_readings 并回退运行时计算；可执行 rebuild_phonetic_cache 重建。",
                db_engine,
                PHONETIC_ENGINE,
            )
        opts = PhoneticOptions(cli=opts.cli, config=opts.config, use_compiled_readings=False)
    return [CompiledMatcher(m, opts) for m in all_memes(conn) if m.matcher is not None]


def _check_context_constraints(text: str, start: int, end: int, cons: Constraints) -> bool:
    if not cons.forbid_context and not cons.require_context:
        return True
    return check_constraints(text, start, end, cons, None, text[start:end])


def _excluded(cm: CompiledMatcher, text: str, start: int, end: int) -> bool:
    if not cm.exclude_surface:
        return False
    surface = text[start:end]
    lower = surface.lower()
    return any(s and (s == surface or s.lower() == lower) for s in cm.exclude_surface)


@dataclass(slots=True)
class _Cand:
    tier: int
    confidence: float
    method: str
    start: int
    end: int
    excerpt: str
    score: float
    phonetic: float | None = None


def _better(a: _Cand, b: _Cand | None) -> bool:
    if b is None:
        return True
    if a.tier != b.tier:
        return a.tier < b.tier
    if a.confidence != b.confidence:
        return a.confidence > b.confidence
    la = a.end - a.start
    lb = b.end - b.start
    if la != lb:
        return la > lb
    return a.start < b.start


def _phon_conf(score: float) -> float:
    return 0.72 + 0.18 * score


def match_compiled(
    cm: CompiledMatcher,
    text: str,
    ctx_lines: list[str] | None = None,
) -> MatchHit | None:
    cons = cm.constraints if cm.constraints is not None else Constraints()
    at = analyze(text)
    cands: list[_Cand] = []

    # Tier 1: lex fast path
    spans = at.get_word_spans() if cons.forbid_inner else None
    all_lex = cm.all_lex_terms()
    if all_lex:
        hit = find_terms(text, all_lex, cons, spans)
        if hit is not None:
            cands.append(
                _Cand(
                    tier=1,
                    confidence=0.95,
                    method="lexicon",
                    start=hit.start,
                    end=hit.end,
                    excerpt=hit.term,
                    score=1.0,
                )
            )

    # Tier 1: skeleton exact
    for p in cm.skeletons:
        hit = scan_pattern(at, p, allow_all=False, exact_only=True)
        if hit is None or not _check_context_constraints(text, hit.start, hit.end, cons):
            continue
        cands.append(
            _Cand(
                tier=1,
                confidence=0.90,
                method="skeleton",
                start=hit.start,
                end=hit.end,
                excerpt=text[hit.start:hit.end],
                score=1.0,
            )
        )

    # Tier 2: continuous phonetic (skip if Tier 1 already matched)
    if cm.alpha > 0.0 and not cands:
        for lset in cm.lex_sets:
            for p in lset.compiled:
                def _accept_lex(h: UnitHit, _p: CompiledPattern = p) -> bool:
                    if _excluded(cm, text, h.start, h.end):
                        return False
                    return check_constraints(text, h.start, h.end, cons, at.get_word_spans(), _p.source)

                hit = scan_pattern(at, p, allow_all=(p.Lhan >= 3), exact_only=False, accept=_accept_lex)
                if hit is None:
                    continue
                if hit.score >= 1.0 - 1e-9:
                    cands.append(
                        _Cand(
                            tier=1,
                            confidence=0.95,
                            method="lexicon",
                            start=hit.start,
                            end=hit.end,
                            excerpt=text[hit.start:hit.end],
                            score=1.0,
                        )
                    )
                    continue
                if hit.score < phonetic_threshold(p.L, p.Lhan, cm.alpha):
                    continue
                cands.append(
                    _Cand(
                        tier=2,
                        confidence=_phon_conf(hit.score),
                        method="phonetic",
                        start=hit.start,
                        end=hit.end,
                        excerpt=text[hit.start:hit.end],
                        score=hit.score,
                        phonetic=hit.score,
                    )
                )

        for p in cm.skeletons:
            def _accept_skel(h: UnitHit) -> bool:
                return (not _excluded(cm, text, h.start, h.end)) and _check_context_constraints(
                    text, h.start, h.end, cons
                )

            hit = scan_pattern(at, p, allow_all=(p.Lhan >= 3), exact_only=False, accept=_accept_skel)
            if hit is None or hit.score >= 1.0 - 1e-9:
                continue
            if hit.score < phonetic_threshold(p.L, p.Lhan, cm.alpha):
                continue
            cands.append(
                _Cand(
                    tier=2,
                    confidence=_phon_conf(hit.score),
                    method="phonetic",
                    start=hit.start,
                    end=hit.end,
                    excerpt=text[hit.start:hit.end],
                    score=hit.score,
                    phonetic=hit.score,
                )
            )

    # Tier 3: interaction
    if cm.interactions and ctx_lines and not cands:
        for pat in cm.interactions:
            ihit = match_interaction(ctx_lines, pat, cm.alpha)
            if ihit is None or not _check_context_constraints(text, ihit.start, ihit.end, cons):
                continue
            cands.append(
                _Cand(
                    tier=3,
                    confidence=0.80,
                    method="interaction",
                    start=ihit.start,
                    end=ihit.end,
                    excerpt=ihit.matched,
                    score=0.0,
                )
            )

    if not cands:
        return None
    best = cands[0]
    for c in cands[1:]:
        if _better(c, best):
            best = c
    return MatchHit(
        meme_id=cm.meme.id,
        name=cm.meme.name,
        meme_class=cm.meme.meme_class,
        start=best.start,
        end=best.end,
        excerpt=best.excerpt,
        tier=best.tier,
        confidence=best.confidence,
        method=best.method,
        phonetic_score=best.phonetic,
    )


def _dedup(hits: list[MatchHit]) -> list[MatchHit]:
    hits.sort(key=lambda h: (h.tier, -(h.end - h.start), h.meme_id))
    kept: list[MatchHit] = []
    for h in hits:
        if any(h.start < k.end and k.start < h.end for k in kept):
            continue
        kept.append(h)
    kept.sort(key=lambda h: (h.start, h.meme_id))
    return kept


def vector_nearest(
    conn: sqlite3.Connection,
    text: str,
    embedder: Embedder,
    topk: int = 5,
) -> list[tuple[str, float]]:
    rows = conn.execute("SELECT meme_id, idx, dim, vec FROM meme_vectors ORDER BY meme_id, idx").fetchall()
    if not rows:
        return []
    q = embedder.embed([text])
    if not q:
        return []
    query = q[0]
    best: dict[str, float] = {}
    for r in rows:
        if int(r["dim"]) != len(query):
            logger.warning("向量库维度不一致，本次跳过向量兜底")
            return []
        s = cosine(blob_to_vec(r["vec"]), query)
        mid = str(r["meme_id"])
        if s > best.get(mid, -1.0):
            best[mid] = s
    return sorted(best.items(), key=lambda kv: -kv[1])[:topk]


def lookup(
    conn: sqlite3.Connection,
    text: str,
    ctx_lines: list[str] | None = None,
    vector_threshold: float = 0.6,
    embedder: Embedder | None = None,
    max_vector_hits: int = 3,
    phonetic: PhoneticOptions | None = None,
) -> list[MatchHit]:
    matchers = load_matchers(conn, phonetic)
    hits: list[MatchHit] = []
    vetoed: set[str] = set()
    for cm in matchers:
        h = match_compiled(cm, text, ctx_lines)
        if h is not None:
            hits.append(h)
        elif any(t and t in text for t in cm.all_lex_terms()):
            vetoed.add(cm.meme.id)

    deduped = _dedup(hits)
    emb = embedder or get_embedder()
    if emb.available:
        for meme_id, score in vector_nearest(conn, text, emb, max_vector_hits):
            if score < vector_threshold:
                continue
            if any(h.meme_id == meme_id for h in deduped) or meme_id in vetoed:
                continue
            m = get_meme(conn, meme_id)
            if m is None:
                continue
            deduped.append(
                MatchHit(
                    meme_id=meme_id,
                    name=m.name,
                    meme_class=m.meme_class,
                    start=0,
                    end=len(text),
                    excerpt=text[:40],
                    tier=4,
                    confidence=min(score, 0.7),
                    method="vector",
                )
            )
        deduped.sort(key=lambda h: (h.tier, -h.confidence, h.meme_id))
    return deduped


def scan_texts(
    matchers: list[CompiledMatcher],
    texts: list[tuple[str, list[str] | None]],
) -> tuple[dict[str, int], dict[str, set[str]], dict[str, set[str]]]:
    counts: dict[str, int] = {}
    excerpts: dict[str, set[str]] = {}
    phonetic_excerpts: dict[str, set[str]] = {}
    for t, ctx in texts:
        for cm in matchers:
            h = match_compiled(cm, t, ctx)
            if h is None:
                continue
            counts[cm.meme.id] = counts.get(cm.meme.id, 0) + 1
            excerpts.setdefault(cm.meme.id, set()).add(h.excerpt)
            if h.tier == 2:
                phonetic_excerpts.setdefault(cm.meme.id, set()).add(h.excerpt)
    return counts, excerpts, phonetic_excerpts
