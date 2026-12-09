"""Rich cell stream with lazy phonetic annotation and bounded LRU cache."""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass

from ..tokenize import segment
from .pinyin import CharReadings, read_char_sequence

_RE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_RE_SUB = re.compile(
    r"^(https?://\S+|www\.\S+|b23\.tv/\S+|bilibili\.com/\S+|\[[^\[\]\r\n]{1,128}\]|@[^\s@：:，,。！？~]{1,30})"
)
_RE_NUM = re.compile(r"^[0-9０-９]+(?:[.,，][0-9０-９]+)*[%％]?")
_RE_ASCII = re.compile(r"^[A-Za-z0-9]+")
_RE_WS = re.compile(r"^\s+")
_RE_URL_PREFIX = re.compile(r"^(https?|www\.|b23\.tv|bilibili\.com)")


@dataclass(slots=True)
class RichCell:
    kind: str  # 'han' | 'ascii' | 'slot' | 'punct'
    surface: str
    start: int
    end: int
    py: str | None = None
    tone: int | None = None
    py_all: list[str] | None = None
    fuzzy: list[str] | None = None
    initial: str | None = None


def _slot_surface(token: str) -> str:
    if _RE_URL_PREFIX.match(token):
        return "<url>"
    if token.startswith("["):
        return "<emo>"
    return "<at>"


def _build_cells(raw: str) -> list[RichCell]:
    cells: list[RichCell] = []
    i = 0
    n = len(raw)
    while i < n:
        rest = raw[i:]
        m = _RE_WS.match(rest)
        if m:
            i += m.end()
            continue
        m = _RE_SUB.match(rest)
        if m:
            tok = m.group(0)
            cells.append(RichCell(kind="slot", surface=_slot_surface(tok), start=i, end=i + len(tok)))
            i += len(tok)
            continue
        ch = raw[i]
        if _RE_HAN.match(ch):
            cells.append(RichCell(kind="han", surface=ch, start=i, end=i + 1))
            i += 1
            continue
        m = _RE_NUM.match(rest)
        if m:
            tok = m.group(0)
            cells.append(RichCell(kind="slot", surface="<num>", start=i, end=i + len(tok)))
            i += len(tok)
            continue
        m = _RE_ASCII.match(rest)
        if m:
            tok = m.group(0)
            cells.append(RichCell(kind="ascii", surface=tok, start=i, end=i + len(tok)))
            i += len(tok)
            continue
        cells.append(RichCell(kind="punct", surface=ch, start=i, end=i + 1))
        i += 1
    return cells


def _build_word_spans(raw: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    for tok in segment(raw):
        end = pos + len(tok)
        if tok.strip():
            spans.append((pos, end))
        pos = end
    return spans


def initial_class(initial: str | None) -> str:
    if not initial:
        return ""
    return "l" if initial == "n" else initial


class AnalyzedText:
    """Lazy-computed rich cell stream and start indices for a raw text string."""

    __slots__ = (
        "raw",
        "_cells",
        "_phonetic_ready",
        "_spans",
        "_start_index",
        "_literal_index",
        "_cell_token",
    )

    def __init__(self, raw: str) -> None:
        self.raw = raw
        self._cells: list[RichCell] | None = None
        self._phonetic_ready = False
        self._spans: list[tuple[int, int]] | None = None
        self._start_index: dict[str, list[int]] | None = None
        self._literal_index: dict[str, list[int]] | None = None
        self._cell_token: list[int] | None = None

    def get_cells(self) -> list[RichCell]:
        if self._cells is None:
            self._cells = _build_cells(self.raw)
        return self._cells

    def get_word_spans(self) -> list[tuple[int, int]]:
        if self._spans is None:
            self._spans = _build_word_spans(self.raw)
        return self._spans

    def ensure_phonetic(self) -> None:
        if self._phonetic_ready:
            return
        self._phonetic_ready = True
        han_cells = [c for c in self.get_cells() if c.kind == "han"]
        if not han_cells:
            return
        try:
            readings = read_char_sequence("".join(c.surface for c in han_cells))
        except Exception:
            readings = []
        if len(readings) != len(han_cells):
            readings = []
            for c in han_cells:
                try:
                    rs = read_char_sequence(c.surface)
                    readings.append(rs[0] if rs else CharReadings("", 0, [], []))
                except Exception:
                    readings.append(CharReadings("", 0, [], []))
        for cell, r in zip(han_cells, readings):
            cell.py = r.py
            cell.tone = r.tone
            cell.py_all = r.py_all
            cell.fuzzy = r.fuzzy
            cell.initial = r.py[0] if r.py else ""

    def get_cell_token_map(self) -> list[int]:
        if self._cell_token is not None:
            return self._cell_token
        cells = self.get_cells()
        spans = self.get_word_spans()
        cell_token = [-1] * len(cells)
        t = 0
        ns = len(spans)
        for i, cell in enumerate(cells):
            off = cell.start
            while t < ns and spans[t][1] <= off:
                t += 1
            if t < ns and spans[t][0] <= off < spans[t][1]:
                cell_token[i] = t
        self._cell_token = cell_token
        return cell_token

    def get_start_index(self, literal_only: bool = False) -> dict[str, list[int]]:
        if literal_only:
            if self._literal_index is not None:
                return self._literal_index
        else:
            self.ensure_phonetic()
            if self._start_index is not None:
                return self._start_index

        idx_map: dict[str, list[int]] = {}

        def _add(key: str, pos: int) -> None:
            lst = idx_map.get(key)
            if lst is not None:
                lst.append(pos)
            else:
                idx_map[key] = [pos]

        for i, cell in enumerate(self.get_cells()):
            if cell.kind == "han":
                _add(f"x:{cell.surface}", i)
                if literal_only:
                    continue
                if cell.initial:
                    _add(f"h:{initial_class(cell.initial)}", i)
                for py in cell.py_all or ():
                    if py:
                        _add(f"h:{initial_class(py[0])}", i)
            elif cell.kind == "ascii":
                lower = cell.surface.lower()
                _add(f"a:{lower}", i)
                _add(f"x:{lower}", i)
                if not literal_only and lower:
                    _add(f"h:{initial_class(lower[0])}", i)
            elif cell.kind == "punct":
                _add(f"p:{cell.surface}", i)
                _add(f"x:{cell.surface}", i)
            else:
                _add(f"s:{cell.surface}", i)

        if literal_only:
            self._literal_index = idx_map
        else:
            self._start_index = idx_map
        return idx_map


ANALYSIS_LRU_MAX = 4096
_analysis_cache: OrderedDict[str, AnalyzedText] = OrderedDict()


def analyze(raw: str) -> AnalyzedText:
    hit = _analysis_cache.get(raw)
    if hit is not None:
        _analysis_cache.move_to_end(raw)
        return hit
    at = AnalyzedText(raw)
    _analysis_cache[raw] = at
    if len(_analysis_cache) > ANALYSIS_LRU_MAX:
        _analysis_cache.popitem(last=False)
    return at


def clear_analysis_cache() -> None:
    _analysis_cache.clear()
