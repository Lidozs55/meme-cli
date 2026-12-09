"""Tier 3 interaction matcher (trigger -> response across recent chat lines)."""

from __future__ import annotations

from dataclasses import dataclass

from ..models import PatternSpec
from ..phonetic.cells import analyze
from .units import CompiledPattern, UnitHit, compile_side, phonetic_threshold, scan_pattern


@dataclass(slots=True)
class InteractionHit:
    start: int
    end: int
    matched: str


@dataclass(slots=True)
class CompiledInteraction:
    trigger: list[CompiledPattern]
    response: list[CompiledPattern]


def compile_interaction(
    pat: PatternSpec,
    overrides: dict[str, list[str]] | None = None,
    precomputed: dict[str, list[str]] | None = None,
) -> CompiledInteraction:
    if pat.kind != "interaction" or pat.trigger is None or pat.response is None:
        return CompiledInteraction(trigger=[], response=[])
    return CompiledInteraction(
        trigger=compile_side(pat.trigger, overrides, precomputed),
        response=compile_side(pat.response, overrides, precomputed),
    )


def match_side(
    text: str,
    pats: list[CompiledPattern],
    alpha: float,
) -> tuple[UnitHit, bool] | None:
    if not text or not pats:
        return None
    at = analyze(text)
    for p in pats:
        hit = scan_pattern(at, p, allow_all=False, exact_only=True)
        if hit is not None:
            return (hit, True)
    if alpha <= 0.0:
        return None
    best: tuple[UnitHit, bool] | None = None
    for p in pats:
        hit = scan_pattern(at, p, allow_all=(p.Lhan >= 3), exact_only=False)
        if hit is None or hit.score >= 1.0:
            continue
        if hit.score < phonetic_threshold(p.L, p.Lhan, alpha):
            continue
        if best is None or hit.score > best[0].score:
            best = (hit, False)
    return best


def match_interaction(
    lines: list[str],
    pat: CompiledInteraction,
    alpha: float,
) -> InteractionHit | None:
    if not lines:
        return None
    last = lines[-1]
    resp = match_side(last, pat.response, alpha)
    if resp is None:
        return None
    for prev in lines[-3:-1]:
        if match_side(prev, pat.trigger, alpha) is not None:
            return InteractionHit(
                start=resp[0].start,
                end=resp[0].end,
                matched=last[resp[0].start:resp[0].end],
            )
    return None
