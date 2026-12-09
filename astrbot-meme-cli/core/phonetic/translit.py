"""Cross-script transliteration (Soramimi / 空耳) similarity scoring."""

from __future__ import annotations

import math
import re
from collections import OrderedDict
from dataclasses import dataclass

from .arpabet import (
    Syllable,
    english_words_syllables,
    is_known_word,
    parse_pinyin_syllable,
    spell_syllable,
)
from .pinyin import read_char_sequence

TRANSLIT_MIN_SCORE = 0.66

_RE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_RE_LATIN_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
_RE_SKIP_CHAR = re.compile(r"[\s0-9.'’@\-_]")
_RE_LATIN_RUN = re.compile(r"[A-Za-z0-9'’\s.@\-_]+")
_RE_VOWEL_LETTER = re.compile(r"[aeiouy]", re.IGNORECASE)
_RE_ALL_CAPS = re.compile(r"^[A-Z0-9\s.@\-_]+$")

_ONSET_CLASS: dict[str, str] = {
    "b": "lab", "p": "lab", "m": "lab", "f": "lab", "w": "lab",
    "d": "alv", "t": "alv",
    "s": "sib", "sh": "sib", "z": "sib", "zh": "sib", "c": "sib", "ch": "sib",
    "n": "nasal", "l": "nasal",
    "j": "pal", "q": "pal", "x": "pal", "y": "pal",
    "g": "vel", "k": "vel", "h": "vel",
}

_NUCLEUS_FAMILY: dict[str, str] = {
    "a": "a", "ai": "a", "ao": "a", "an": "a", "ang": "a",
    "e": "e", "ei": "e", "en": "e", "eng": "e", "er": "e",
    "i": "i", "ia": "i", "ie": "i", "iao": "i", "iu": "i",
    "ian": "i", "iang": "i", "in": "i", "ing": "i", "iong": "i",
    "o": "o", "ou": "o", "ong": "o",
    "u": "u", "ua": "u", "uo": "u", "ui": "u", "uan": "u", "uang": "u", "un": "u",
    "ü": "ü", "ue": "ü", "üe": "ü", "üan": "ü", "ün": "ü",
}

_NUCLEUS_COST: dict[tuple[str, str], float] = {
    ("a", "e"): 0.35, ("a", "o"): 0.5, ("a", "i"): 0.55, ("a", "u"): 0.6, ("a", "ü"): 0.6,
    ("e", "o"): 0.3, ("e", "i"): 0.45, ("e", "u"): 0.55, ("e", "ü"): 0.5,
    ("i", "u"): 0.5, ("i", "ü"): 0.25,
    ("u", "o"): 0.35, ("u", "ü"): 0.4, ("o", "ü"): 0.6,
}


@dataclass(slots=True)
class HanSegment:
    surface: str
    syl: Syllable
    kind: str = "han"


@dataclass(slots=True)
class EnSegment:
    text: str
    syls: list[Syllable]
    kind: str = "en"


ScriptSegment = HanSegment | EnSegment


def _onset_cost(a: str, b: str) -> float:
    if not a and not b:
        return 0.0
    if not a or not b:
        return 0.35
    if a == b:
        return 0.0
    ca = _ONSET_CLASS.get(a)
    cb = _ONSET_CLASS.get(b)
    return 0.2 if (ca and ca == cb) else 0.9


def _nucleus_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    fa = _NUCLEUS_FAMILY.get(a, a)
    fb = _NUCLEUS_FAMILY.get(b, b)
    if fa == fb:
        return 0.2
    return _NUCLEUS_COST.get((fa, fb), _NUCLEUS_COST.get((fb, fa), 0.8))


def _coda_cost(a: str, b: str) -> float:
    if a == b:
        return 0.0
    if a in ("n", "ng", "m") and b in ("n", "ng", "m"):
        return 0.15
    if not a or not b:
        return 0.3
    return 0.5


def syllable_cost(a: Syllable, b: Syllable) -> float:
    return min(0.95, _onset_cost(a.onset, b.onset) + _nucleus_cost(a.nucleus, b.nucleus) + _coda_cost(a.coda, b.coda))


def sequence_distance(a: list[Syllable], b: list[Syllable]) -> float:
    na, nb = len(a), len(b)
    dp = [[0.0] * (nb + 1) for _ in range(na + 1)]
    for i in range(na + 1):
        dp[i][0] = float(i)
    for j in range(nb + 1):
        dp[0][j] = float(j)
    for i in range(1, na + 1):
        for j in range(1, nb + 1):
            dp[i][j] = min(
                dp[i - 1][j] + 1.0,
                dp[i][j - 1] + 1.0,
                dp[i - 1][j - 1] + syllable_cost(a[i - 1], b[j - 1]),
            )
    return dp[na][nb]


_han_cache: OrderedDict[str, list[Syllable] | None] = OrderedDict()
_en_cache: OrderedDict[str, list[list[Syllable]]] = OrderedDict()
_seg_cache: OrderedDict[str, list[ScriptSegment] | None] = OrderedDict()
_CACHE_MAX = 2048


def han_syllables(text: str) -> list[Syllable] | None:
    if text in _han_cache:
        _han_cache.move_to_end(text)
        return _han_cache[text]
    res: list[Syllable] | None = None
    if text and all(_RE_HAN.match(ch) for ch in text):
        readings = read_char_sequence(text)
        if len(readings) == len(text) and all(r.py for r in readings):
            res = [parse_pinyin_syllable(r.py) for r in readings]
    _han_cache[text] = res
    if len(_han_cache) > _CACHE_MAX:
        _han_cache.popitem(last=False)
    return res


def _english_syllables(text: str) -> list[list[Syllable]]:
    if text in _en_cache:
        _en_cache.move_to_end(text)
        return _en_cache[text]
    out = english_words_syllables(text)
    _en_cache[text] = out
    if len(_en_cache) > _CACHE_MAX:
        _en_cache.popitem(last=False)
    return out


def _looks_like_name(text: str) -> bool:
    words = re.findall(r"[A-Za-z]+", text)
    if not words:
        return False
    first = words[0]
    if not _RE_VOWEL_LETTER.search(text):
        return False
    if len(words) == 1 and len(first) <= 3:
        return False
    if re.search(r"[0-9@]", text):
        return True
    if len(words) >= 2:
        return True
    if _RE_ALL_CAPS.match(text) and len(first) <= 4:
        return False
    if any("A" <= ch <= "Z" for ch in text):
        return True
    return not is_known_word(first)


def parse_segments(text: str) -> list[ScriptSegment] | None:
    if text in _seg_cache:
        _seg_cache.move_to_end(text)
        return _seg_cache[text]
    han_chars: list[str] = []
    tokens: list[tuple[str, int | str, str]] = []
    i = 0
    ok = True
    n = len(text)
    while i < n:
        ch = text[i]
        if _RE_SKIP_CHAR.match(ch):
            i += 1
            continue
        if _RE_HAN.match(ch):
            tokens.append(("han", len(han_chars), ch))
            han_chars.append(ch)
            i += 1
            continue
        m = _RE_LATIN_WORD.match(text, i)
        if m:
            tokens.append(("en", m.group(0), ""))
            i = m.end()
            continue
        ok = False
        break

    out: list[ScriptSegment] | None = None
    if ok and tokens:
        han_syls = han_syllables("".join(han_chars)) if han_chars else []
        if not han_chars or han_syls is not None:
            built: list[ScriptSegment] = []
            valid = True
            for kind, val, surf in tokens:
                if kind == "han":
                    assert han_syls is not None
                    built.append(HanSegment(surface=surf, syl=han_syls[int(val)]))
                else:
                    en_list = _english_syllables(str(val))
                    if not en_list or not en_list[0]:
                        valid = False
                        break
                    built.append(EnSegment(text=str(val), syls=en_list[0]))
            if valid:
                out = built

    _seg_cache[text] = out
    if len(_seg_cache) > _CACHE_MAX:
        _seg_cache.popitem(last=False)
    return out


def phrase_phonetic_key(text: str) -> str | None:
    segs = parse_segments(text)
    if not segs:
        return None
    parts: list[str] = []
    for s in segs:
        if isinstance(s, HanSegment):
            parts.append(spell_syllable(s.syl.onset, s.syl.nucleus, s.syl.coda))
        else:
            for syl in s.syls:
                parts.append(spell_syllable(syl.onset, syl.nucleus, syl.coda))
    return " ".join(parts)


def segment_alignment_distance(
    en_side: list[ScriptSegment],
    han_side: list[HanSegment],
) -> float | None:
    n = len(en_side)
    m = len(han_side)
    if not n or m < n:
        return None
    inf = math.inf
    prev = [inf] * (m + 1)
    prev[0] = 0.0
    for seg in en_side:
        cur = [inf] * (m + 1)
        for j in range(m + 1):
            if not math.isfinite(prev[j]):
                continue
            if isinstance(seg, HanSegment):
                if j + 1 > m:
                    continue
                target = han_side[j]
                cost = 0.0 if (seg.surface and seg.surface == target.surface) else syllable_cost(seg.syl, target.syl)
                if prev[j] + cost < cur[j + 1]:
                    cur[j + 1] = prev[j] + cost
            else:
                for k in range(1, 4):
                    if j + k > m:
                        break
                    sl = [h.syl for h in han_side[j:j + k]]
                    dist = sequence_distance(seg.syls, sl) / max(len(seg.syls), k)
                    if prev[j] + dist < cur[j + k]:
                        cur[j + k] = prev[j] + dist
        prev = cur
    total = prev[m]
    if not math.isfinite(total):
        return None
    return total / n


def _all_latin_runs_look_like_names(text: str) -> bool:
    runs = [r.strip() for r in _RE_LATIN_RUN.findall(text)]
    latin_runs = [r for r in runs if re.search(r"[A-Za-z]", r)]
    if not latin_runs:
        return False
    return all(_looks_like_name(r) for r in latin_runs)


def transliteration_score(a: str, b: str) -> float | None:
    seg_a = parse_segments(a)
    seg_b = parse_segments(b)
    if not seg_a or not seg_b:
        return None
    a_has_en = any(isinstance(s, EnSegment) for s in seg_a)
    b_has_en = any(isinstance(s, EnSegment) for s in seg_b)
    if a_has_en == b_has_en:
        return None
    en_side = seg_a if a_has_en else seg_b
    en_raw = a if a_has_en else b
    han_side = [s for s in (seg_b if a_has_en else seg_a) if isinstance(s, HanSegment)]
    if len(han_side) < 2:
        return None
    if not _all_latin_runs_look_like_names(en_raw):
        return None
    dist = segment_alignment_distance(en_side, han_side)
    if dist is None:
        return None
    return max(0.0, min(1.0, 1.0 - dist))


def clear_translit_caches() -> None:
    _han_cache.clear()
    _en_cache.clear()
    _seg_cache.clear()
