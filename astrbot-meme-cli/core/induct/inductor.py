"""Meme add and iterate workflows with matcher compilation, backtest, and family closure."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any, Sequence

from .. import audit
from .. import candidates as cand_mod
from .. import entries as entry_mod
from ..db import tx
from ..errors import MatcherError, MemeError, not_found
from ..ids import next_id
from ..models import Birth, DriftEntry, InductionOutput, Lineage, Meme, now_iso, today_iso
from ..phonetic.translit import TRANSLIT_MIN_SCORE, transliteration_score
from .backtest import BacktestResult, run_backtest
from .compile_matcher import validate_and_compile


@dataclass(slots=True)
class InductResult:
    meme: Meme
    closed_cids: list[str] = field(default_factory=list)
    transliteration_suggestions: list[dict[str, Any]] = field(default_factory=list)
    backtest: BacktestResult | None = None


def _translit_suggestions(conn: sqlite3.Connection, name: str, aliases: Sequence[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    existing = {name, *aliases}
    for cand in cand_mod.all_active(conn):
        if cand.head in existing:
            continue
        score = transliteration_score(name, cand.head)
        if score is not None and score >= TRANSLIT_MIN_SCORE:
            out.append({"cid": cand.cid, "head": cand.head, "score": round(score, 3)})
    out.sort(key=lambda x: -float(x["score"]))
    return out[:5]


def _close_family_candidates(
    conn: sqlite3.Connection,
    name: str,
    aliases: Sequence[str],
    explicit_cids: Sequence[str],
) -> list[str]:
    names = {name, *aliases}
    to_close: list[str] = list(explicit_cids)
    for cand in cand_mod.all_active(conn):
        if cand.head in names and cand.cid not in to_close:
            to_close.append(cand.cid)
    if to_close:
        cand_mod.mark_inducted(conn, to_close)
    return to_close


def add_meme(
    conn: sqlite3.Connection,
    entry: InductionOutput,
    cids: Sequence[str] = (),
    holdout_texts: Sequence[str] = (),
    force: bool = False,
) -> InductResult:
    existing = entry_mod.resolve(conn, entry.name)
    if existing is not None:
        raise MemeError(
            "MEME_DUPLICATE",
            f"词条已存在：{existing.id} {existing.name}",
            f"请改用 iterate {existing.id} 修订既有词条，不要重复入库。",
        )

    compiled_matcher = None
    if entry.matcher is not None:
        try:
            compiled_matcher = validate_and_compile(entry.matcher)
        except MatcherError as exc:
            raise MemeError("MEME_MATCHER_INVALID", str(exc), "修正 matcher 字段后重试。") from exc

    now = now_iso()
    mid = next_id(conn, "m")
    meme = Meme(
        id=mid,
        name=entry.name,
        aliases=list(entry.aliases),
        meme_class=entry.meme_class,
        lineage=Lineage(parent=entry.lineage_parent, mutation=entry.lineage_mutation),
        state="observing",
        birth=Birth(circa=entry.birth_circa),
        matcher=compiled_matcher,
        card=entry.card,
        examples=list(entry.examples),
        created_at=now,
        updated_at=now,
    )

    samples = list(holdout_texts) or list(entry.examples)
    bt: BacktestResult | None = None
    if compiled_matcher is not None and samples and not force:
        bt = run_backtest(conn, meme, samples)
        if not bt.passed:
            raise MemeError(
                "MEME_BACKTEST_FAIL",
                f"回测未通过：recall={bt.recall} precision={bt.precision} "
                f"漏报={bt.missed_positives[:2]} 误报={bt.false_positives[:2]}",
                "按漏报/误报样例收紧或调整 matcher，或确认后加 force=True 跳过。",
            )

    with tx(conn):
        entry_mod.save(conn, meme)
        closed = _close_family_candidates(conn, meme.name, meme.aliases, cids)
        audit.record(
            conn,
            meme.id,
            "add",
            "add",
            {
                "cids": closed,
                "force": force,
                "notes": entry.notes,
            },
        )

    suggestions = _translit_suggestions(conn, meme.name, meme.aliases)
    return InductResult(
        meme=meme,
        closed_cids=closed,
        transliteration_suggestions=suggestions,
        backtest=bt,
    )


def iterate_meme(
    conn: sqlite3.Connection,
    ref: str,
    entry: InductionOutput,
    cids: Sequence[str] = (),
    holdout_texts: Sequence[str] = (),
    force: bool = False,
) -> InductResult:
    meme = entry_mod.resolve(conn, ref)
    if meme is None:
        raise not_found(ref)

    compiled_matcher = None
    if entry.matcher is not None:
        try:
            compiled_matcher = validate_and_compile(entry.matcher)
        except MatcherError as exc:
            raise MemeError("MEME_MATCHER_INVALID", str(exc), "修正 matcher 字段后重试。") from exc

    old_gist = meme.card.gist
    meme.name = entry.name
    meme.aliases = list(entry.aliases)
    meme.meme_class = entry.meme_class
    meme.birth = Birth(circa=entry.birth_circa)
    meme.lineage = Lineage(parent=entry.lineage_parent, mutation=entry.lineage_mutation)
    meme.card = entry.card
    meme.examples = list(entry.examples)
    meme.matcher = compiled_matcher
    if old_gist and entry.card.gist and old_gist != entry.card.gist:
        meme.drift.append(DriftEntry(period=today_iso()[:7], change=f"{old_gist} -> {entry.card.gist}"))

    samples = list(holdout_texts) or list(entry.examples)
    bt: BacktestResult | None = None
    if compiled_matcher is not None and samples and not force:
        bt = run_backtest(conn, meme, samples)
        if not bt.passed:
            raise MemeError(
                "MEME_BACKTEST_FAIL",
                f"回测未通过：recall={bt.recall} precision={bt.precision}",
                "按漏报/误报样例修订 matcher，或加 force=True 跳过。",
            )

    with tx(conn):
        entry_mod.save(conn, meme)
        closed = _close_family_candidates(conn, meme.name, meme.aliases, cids)
        audit.record(
            conn,
            meme.id,
            "iterate",
            "edit",
            {
                "cids": closed,
                "force": force,
                "notes": entry.notes,
            },
        )

    suggestions = _translit_suggestions(conn, meme.name, meme.aliases)
    return InductResult(
        meme=meme,
        closed_cids=closed,
        transliteration_suggestions=suggestions,
        backtest=bt,
    )
