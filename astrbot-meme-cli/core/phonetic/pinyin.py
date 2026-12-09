"""Pinyin phonetic layer powered by pypinyin."""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass

from pypinyin import Style, pinyin as _pypinyin

_RE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_RE_SPLIT_TONE = re.compile(r"^([a-zü]+)([0-5])$")
_RE_ALPHA_PY = re.compile(r"^[a-zü]+$")

_TONE_MARKS: dict[str, tuple[str, int]] = {
    "ā": ("a", 1), "á": ("a", 2), "ǎ": ("a", 3), "à": ("a", 4),
    "ē": ("e", 1), "é": ("e", 2), "ě": ("e", 3), "è": ("e", 4),
    "ī": ("i", 1), "í": ("i", 2), "ǐ": ("i", 3), "ì": ("i", 4),
    "ō": ("o", 1), "ó": ("o", 2), "ǒ": ("o", 3), "ò": ("o", 4),
    "ū": ("u", 1), "ú": ("u", 2), "ǔ": ("u", 3), "ù": ("u", 4),
    "ǖ": ("ü", 1), "ǘ": ("ü", 2), "ǚ": ("ü", 3), "ǜ": ("ü", 4),
    "ń": ("n", 2), "ň": ("n", 3), "ǹ": ("n", 4), "ḿ": ("m", 2),
}


@dataclass(slots=True)
class CharReadings:
    py: str
    tone: int
    py_all: list[str]
    fuzzy: list[str]


def split_tone(raw: str) -> tuple[str, int]:
    """'hao2' -> ('hao', 2); 'le5'/'le0' -> ('le', 0)."""
    s = raw.strip().lower().replace("v", "ü")
    m = _RE_SPLIT_TONE.match(s)
    if not m:
        return (s if _RE_ALPHA_PY.match(s) else "", 0)
    tone = int(m.group(2))
    return (m.group(1), 0 if tone == 5 else tone)


def parse_override_reading(raw: str) -> tuple[str, int | None]:
    """Parse matcher.phonetic override ('mao2', 'lv4', or 'māo')."""
    src = raw.strip()
    if not src:
        return ("", None)
    base_chars: list[str] = []
    tone: int | None = None
    for ch in src.lower():
        mark = _TONE_MARKS.get(ch)
        if mark is not None:
            base_chars.append(mark[0])
            tone = mark[1]
        elif ch in "012345":
            n = int(ch)
            tone = 0 if n == 5 else n
        else:
            base_chars.append(ch)
    return ("".join(base_chars).replace("v", "ü"), tone)


def fuzzy_variants(py: str) -> list[str]:
    """Locked 3-group fuzzy pinyin variants: zh/z, ch/c, sh/s; ang/an, eng/en, ing/in; n/l."""
    if not py:
        return []
    initials: list[str]
    if py.startswith("zh"):
        initials = [py, f"z{py[2:]}"]
    elif py.startswith("ch"):
        initials = [py, f"c{py[2:]}"]
    elif py.startswith("sh"):
        initials = [py, f"s{py[2:]}"]
    elif py.startswith("z"):
        initials = [py, f"zh{py[1:]}"]
    elif py.startswith("c"):
        initials = [py, f"ch{py[1:]}"]
    elif py.startswith("s"):
        initials = [py, f"sh{py[1:]}"]
    elif py.startswith("n"):
        initials = [py, f"l{py[1:]}"]
    elif py.startswith("l"):
        initials = [py, f"n{py[1:]}"]
    else:
        initials = [py]

    seen: set[str] = set()
    out: list[str] = []
    for form in initials:
        finals = [form]
        if form.endswith("ang"):
            finals.append(f"{form[:-3]}an")
        elif form.endswith("an"):
            finals.append(f"{form[:-2]}ang")
        elif form.endswith("eng"):
            finals.append(f"{form[:-3]}en")
        elif form.endswith("en"):
            finals.append(f"{form[:-2]}eng")
        elif form.endswith("ing"):
            finals.append(f"{form[:-3]}in")
        elif form.endswith("in"):
            finals.append(f"{form[:-2]}ing")
        for f in finals:
            if f not in seen:
                seen.add(f)
                out.append(f)
    return out


def fuzzy_overlap(a: list[str] | None, b: list[str] | None) -> bool:
    if not a or not b:
        return False
    sa = set(a)
    return any(x in sa for x in b)


def read_char_sequence(han_seq: str) -> list[CharReadings]:
    """Single-pass pinyin annotation for a sequence of Han characters."""
    if not han_seq:
        return []
    primary = _pypinyin(
        han_seq,
        style=Style.TONE3,
        neutral_tone_with_five=True,
        heteronym=False,
        v_to_u=True,
        errors=lambda _: [""],
    )
    hetero = _pypinyin(
        han_seq,
        style=Style.TONE3,
        neutral_tone_with_five=True,
        heteronym=True,
        v_to_u=True,
        errors=lambda _: [""],
    )
    out: list[CharReadings] = []
    for i in range(len(han_seq)):
        raw_p = primary[i][0] if i < len(primary) and primary[i] else ""
        py, tone = split_tone(raw_p)
        py_all_set: dict[str, None] = {}
        if i < len(hetero):
            for r in hetero[i]:
                q_py, _ = split_tone(r)
                if q_py:
                    py_all_set[q_py] = None
        if py:
            py_all_set[py] = None
        out.append(
            CharReadings(
                py=py,
                tone=tone,
                py_all=list(py_all_set.keys()),
                fuzzy=fuzzy_variants(py) if py else [],
            )
        )
    return out


_TONE_KEY_CACHE_MAX = 2048
_tone_key_cache: OrderedDict[str, str | None] = OrderedDict()


def tone_stripped_key(text: str) -> str | None:
    """Space-separated tone-stripped pinyin key for pure-Han candidate heads."""
    if text in _tone_key_cache:
        _tone_key_cache.move_to_end(text)
        return _tone_key_cache[text]

    out: str | None = None
    if text and all(_RE_HAN.match(ch) for ch in text):
        readings = read_char_sequence(text)
        if len(readings) == len(text) and all(r.py for r in readings):
            out = " ".join(r.py for r in readings)

    _tone_key_cache[text] = out
    if len(_tone_key_cache) > _TONE_KEY_CACHE_MAX:
        _tone_key_cache.popitem(last=False)
    return out
