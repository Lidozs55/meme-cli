"""Character-level CellMatcher for literal, skeleton, phonetic, and interaction patterns."""

from __future__ import annotations

import json
import math
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from ..models import InteractionSide
from ..phonetic.cells import AnalyzedText, RichCell, initial_class
from ..phonetic.pinyin import (
    fuzzy_overlap,
    fuzzy_variants,
    parse_override_reading,
    read_char_sequence,
)

_RE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_RE_ASCII = re.compile(r"^[A-Za-z0-9]+")
_SLOT_RE = re.compile(r"^<[a-z]+>$")


@dataclass(slots=True)
class Unit:
    kind: str  # 'han' | 'ascii' | 'punct' | 'slot'
    surface: str
    counted: bool
    py: str = ""
    tone: int | None = None
    fuzzy: list[str] = field(default_factory=list)
    initial: str = ""
    any_slot: bool = False


@dataclass(slots=True)
class CompiledPattern:
    units: list[Unit]
    L: int
    Lhan: int
    source: str
    start_keys: list[str] | None


@dataclass(slots=True)
class UnitHit:
    start_cell: int
    end_cell: int
    start: int
    end: int
    score: float


def _make_pattern(units: list[Unit], source: str) -> CompiledPattern:
    L = 0
    Lhan = 0
    for u in units:
        if not u.counted:
            continue
        L += 1
        if u.kind == "han":
            Lhan += 1
    start_keys: list[str] | None = None
    if units:
        first = units[0]
        if first.kind == "han":
            start_keys = []
            if first.initial:
                start_keys.append(f"h:{initial_class(first.initial)}")
            start_keys.append(f"x:{first.surface}")
        elif first.kind == "ascii":
            start_keys = [f"a:{first.surface}", f"x:{first.surface}"]
        elif first.kind == "punct":
            start_keys = [f"p:{first.surface}"]
        elif first.kind == "slot" and not first.any_slot:
            start_keys = [f"s:{first.surface}"]
    return CompiledPattern(units=units, L=L, Lhan=Lhan, source=source, start_keys=start_keys)


_READINGS_CACHE_MAX = 2048
_readings_cache: OrderedDict[str, dict[int, tuple[str, int | None, list[str]]]] = OrderedDict()


def target_readings(
    text: str,
    overrides: dict[str, list[str]] | None = None,
) -> dict[int, tuple[str, int | None, list[str]]]:
    has_overrides = bool(overrides)
    cache_key = f"{text}\x00{json.dumps(overrides, sort_keys=True, ensure_ascii=False)}" if has_overrides else text
    if cache_key in _readings_cache:
        _readings_cache.move_to_end(cache_key)
        return _readings_cache[cache_key]

    out: dict[int, tuple[str, int | None, list[str]]] = {}
    han_positions = [i for i, ch in enumerate(text) if _RE_HAN.match(ch)]
    if han_positions:
        readings = read_char_sequence("".join(text[i] for i in han_positions))
        for pos, r in zip(han_positions, readings):
            out[pos] = (r.py, r.tone, r.fuzzy)
        if overrides:
            for key, values in overrides.items():
                if not key or not values or key not in text:
                    continue
                key_han = sum(1 for ch in key if _RE_HAN.match(ch))
                if key_han != len(values):
                    continue
                pos_from = 0
                while True:
                    at = text.find(key, pos_from)
                    if at == -1:
                        break
                    pos_from = at + len(key)
                    ordinal = 0
                    for idx in range(at, at + len(key)):
                        if not _RE_HAN.match(text[idx]):
                            continue
                        py, tone = parse_override_reading(values[ordinal] if ordinal < len(values) else "")
                        ordinal += 1
                        if py:
                            out[idx] = (py, tone, fuzzy_variants(py))

    _readings_cache[cache_key] = out
    if len(_readings_cache) > _READINGS_CACHE_MAX:
        _readings_cache.popitem(last=False)
    return out


def _readings_from_precomputed(
    text: str,
    values: list[str],
) -> dict[int, tuple[str, int | None, list[str]]] | None:
    han_positions = [i for i, ch in enumerate(text) if _RE_HAN.match(ch)]
    if len(han_positions) != len(values):
        return None
    out: dict[int, tuple[str, int | None, list[str]]] = {}
    for pos, raw in zip(han_positions, values):
        py, tone = parse_override_reading(raw)
        out[pos] = (py, tone, fuzzy_variants(py) if py else [])
    return out


def extract_target_readings(
    text: str,
    overrides: dict[str, list[str]] | None = None,
) -> list[str]:
    han_positions = [i for i, ch in enumerate(text) if _RE_HAN.match(ch)]
    if not han_positions:
        return []
    rmap = target_readings(text, overrides)
    out: list[str] = []
    for pos in han_positions:
        r = rmap.get(pos)
        if not r or not r[0]:
            out.append("")
        else:
            py, tone, _ = r
            out.append(f"{py}{tone}" if tone is not None else py)
    return out


def compile_literal(
    text: str,
    overrides: dict[str, list[str]] | None = None,
    precomputed: dict[str, list[str]] | None = None,
) -> CompiledPattern:
    units: list[Unit] = []
    pre = precomputed.get(text) if precomputed else None
    readings = (_readings_from_precomputed(text, pre) if pre else None) or target_readings(text, overrides)
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if _RE_HAN.match(ch):
            py, tone, fuzzy = readings.get(i, ("", None, []))
            units.append(
                Unit(
                    kind="han",
                    surface=ch,
                    py=py,
                    tone=tone,
                    fuzzy=fuzzy,
                    initial=py[0] if py else "",
                    counted=True,
                )
            )
            i += 1
            continue
        m = _RE_ASCII.match(text[i:])
        if m:
            tok = m.group(0)
            units.append(Unit(kind="ascii", surface=tok.lower(), counted=True))
            i += len(tok)
            continue
        units.append(Unit(kind="punct", surface=ch, counted=False))
        i += 1
    return _make_pattern(units, text)


def compile_skeleton(
    tokens: list[str],
    overrides: dict[str, list[str]] | None = None,
    precomputed: dict[str, list[str]] | None = None,
) -> CompiledPattern:
    units: list[Unit] = []
    for tok in tokens:
        if _SLOT_RE.match(tok):
            units.append(
                Unit(
                    kind="slot",
                    surface=tok,
                    counted=True,
                    any_slot=(tok in ("<ent>", "<any>")),
                )
            )
        else:
            units.extend(compile_literal(tok, overrides, precomputed).units)
    return _make_pattern(units, " ".join(tokens))


def _han_weight(u: Unit, cell: RichCell, allow_all: bool, exact_only: bool) -> float:
    if cell.kind != "han":
        return 0.0
    if cell.surface == u.surface:
        return 1.0
    if exact_only:
        return 0.0
    if not u.py or not cell.py:
        return 0.0
    if cell.py == u.py:
        if u.tone is not None and cell.tone == u.tone:
            return 0.9
        return 0.75
    if allow_all and cell.py_all and u.py in cell.py_all:
        return 0.75
    if fuzzy_overlap(u.fuzzy, cell.fuzzy):
        return 0.5
    return 0.0


def _match_from(
    cells: list[RichCell],
    cell_token: list[int],
    allow_all: bool,
    exact_only: bool,
    p: CompiledPattern,
    start_cell: int,
    memo: dict[int, tuple[float, int] | None],
) -> tuple[float, int] | None:
    n = len(cells)
    pu = p.units
    m = len(pu)

    def _walk(ui: int, ci: int) -> tuple[float, int] | None:
        if ui >= m:
            return (0.0, ci)
        if ci >= n:
            return None
        key = ui * (n + 1) + ci
        if key in memo:
            return memo[key]
        memo[key] = None
        u = pu[ui]
        cell = cells[ci]
        best: tuple[float, int] | None = None

        def _step(cost: float, nxt: tuple[float, int] | None) -> None:
            nonlocal best
            if nxt is None:
                return
            cand = (cost + nxt[0], nxt[1])
            if best is None or cand[0] > best[0] or (cand[0] == best[0] and cand[1] > best[1]):
                best = cand

        if u.kind == "han":
            if cell.kind == "han":
                w = _han_weight(u, cell, allow_all, exact_only)
                if w > 0.0:
                    _step(w, _walk(ui + 1, ci + 1))
            elif cell.kind == "ascii" and not exact_only:
                chars = cell.surface.lower()
                clen = len(chars)
                if clen and ui + clen <= m:
                    ok = True
                    for j, ch in enumerate(chars):
                        uu = pu[ui + j]
                        if uu.kind != "han" or not uu.initial or ch != uu.initial:
                            ok = False
                            break
                    if ok:
                        _step(clen * 0.25, _walk(ui + clen, ci + 1))
        elif u.kind == "ascii":
            if cell.kind == "ascii" and cell.surface.lower() == u.surface:
                _step(1.0, _walk(ui + 1, ci + 1))
        elif u.kind == "punct":
            if cell.kind == "punct" and cell.surface == u.surface:
                _step(0.0, _walk(ui + 1, ci + 1))
        elif u.kind == "slot":
            if not u.any_slot:
                if cell.kind == "slot" and cell.surface == u.surface:
                    _step(1.0, _walk(ui + 1, ci + 1))
            else:
                t0 = cell_token[ci]
                if t0 >= 0:
                    for end_cell in range(ci + 1, n + 1):
                        tk = cell_token[end_cell - 1]
                        if tk < 0:
                            continue
                        if tk - t0 > 2:
                            break
                        _step(1.0, _walk(ui + 1, end_cell))

        memo[key] = best
        return best

    return _walk(0, start_cell)


def _candidate_starts(at: AnalyzedText, p: CompiledPattern, exact_only: bool) -> list[int]:
    if p.start_keys is None:
        return list(range(len(at.get_cells())))
    keys = [k for k in p.start_keys if not k.startswith("h:")] if exact_only else p.start_keys
    index = at.get_start_index(exact_only)
    seen: set[int] = set()
    out: list[int] = []
    for key in keys:
        for idx in index.get(key, ()):
            if idx not in seen:
                seen.add(idx)
                out.append(idx)
    out.sort()
    return out


def scan_pattern(
    at: AnalyzedText,
    p: CompiledPattern,
    allow_all: bool,
    exact_only: bool,
    accept: Callable[[UnitHit], bool] | None = None,
) -> UnitHit | None:
    if not p.L:
        return None
    cells = at.get_cells()
    cell_token = at.get_cell_token_map()
    memo: dict[int, tuple[float, int] | None] = {}
    best: UnitHit | None = None
    for start in _candidate_starts(at, p, exact_only):
        res = _match_from(cells, cell_token, allow_all, exact_only, p, start, memo)
        if res is None or res[0] <= 0.0:
            continue
        score_sum, end_cell = res
        hit = UnitHit(
            start_cell=start,
            end_cell=end_cell,
            start=cells[start].start,
            end=cells[end_cell - 1].end,
            score=score_sum / p.L,
        )
        if accept is not None and not accept(hit):
            continue
        if best is None or hit.score > best.score or (hit.score == best.score and hit.start < best.start):
            best = hit
    return best


def phonetic_threshold(L: int, Lhan: int, alpha: float) -> float:
    if Lhan <= 1:
        return 1.0
    tol = 0.70 * (1.0 - math.exp(-0.55 * (L - 1)))
    return 1.0 - alpha * tol


def compile_side(
    side: InteractionSide,
    overrides: dict[str, list[str]] | None = None,
    precomputed: dict[str, list[str]] | None = None,
) -> list[CompiledPattern]:
    if side.skel:
        return [compile_skeleton(side.skel, overrides, precomputed)]
    if side.lex:
        return [compile_literal(t, overrides, precomputed) for t in side.lex]
    return []
