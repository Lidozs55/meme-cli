"""English phonetic layer powered by cmudict with grapheme-to-phoneme fallback."""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass

import cmudict as _cmudict


@dataclass(slots=True)
class Syllable:
    onset: str
    nucleus: str
    coda: str


_VOWELS = frozenset({
    "AA", "AE", "AH", "AO", "AW", "AY", "EH", "ER", "EY", "IH", "IY", "OW", "OY", "UH", "UW",
})

_NUCLEUS: dict[str, str] = {
    "AA": "a", "AE": "ai", "AH": "e", "AO": "ao", "AW": "ao", "AY": "ai",
    "EH": "ei", "ER": "er", "EY": "ei", "IH": "i", "IY": "i",
    "OW": "ou", "OY": "ui", "UH": "u", "UW": "u",
}

_ONSET: dict[str, str] = {
    "B": "b", "CH": "ch", "D": "d", "DH": "d", "F": "f", "G": "g", "HH": "h", "JH": "j",
    "K": "k", "L": "l", "M": "m", "N": "n", "NG": "n", "P": "p", "R": "l", "S": "s",
    "SH": "sh", "T": "t", "TH": "s", "V": "w", "W": "w", "Y": "y", "Z": "z", "ZH": "zh",
}

_CODA_SYLLABLE: dict[str, str] = {
    "B": "be", "D": "de", "F": "fu", "G": "ge", "JH": "ji", "K": "ke", "L": "er", "M": "mu",
    "P": "pe", "R": "er", "S": "si", "SH": "shi", "T": "te", "TH": "si", "V": "fu",
    "Z": "zi", "ZH": "zhi", "CH": "chi",
}

_GLIDE: dict[str, str] = {
    "UW": "iu", "UH": "iu", "IY": "i", "IH": "i", "EH": "ie", "AA": "ia",
    "AO": "iao", "EY": "ie", "AH": "ie", "OW": "uo", "AW": "iao", "AY": "iai",
}

_PINYIN_INITIALS = (
    "zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h",
    "j", "q", "x", "r", "z", "c", "s", "y", "w",
)

_RE_NON_ALPHA = re.compile(r"[^a-z]")
_RE_STRESS = re.compile(r"[0-5]$")
_RE_EN_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
_RE_POSSESSIVE = re.compile(r"['’]s$", re.IGNORECASE)
_RE_SILENT_E = re.compile(r"[^aeiou]e$")

_dict_cache: dict[str, list[list[str]]] | None = None
_phones_cache: OrderedDict[str, list[str] | None] = OrderedDict()
_PHONES_CACHE_MAX = 4096


def _load_dict() -> dict[str, list[list[str]]]:
    global _dict_cache
    if _dict_cache is None:
        _dict_cache = _cmudict.dict()
    return _dict_cache


def normalize_phones(phones: list[str] | str) -> list[str]:
    items = phones.strip().split() if isinstance(phones, str) else phones
    return [_RE_STRESS.sub("", p).upper() for p in items if p]


def _epenthetic_vowel(phone: str) -> str:
    if phone in ("S", "Z", "SH", "ZH", "CH", "JH", "R"):
        return "i"
    if phone in ("B", "P", "M", "F", "V"):
        return "o"
    return "e"


def spell_syllable(onset: str, nucleus: str, coda: str) -> str:
    if onset == "y":
        if nucleus == "i":
            return f"yi{coda}"
        if nucleus in ("u", "ü"):
            return f"yu{coda}"
        if nucleus == "ou":
            return f"you{coda}"
        return f"y{nucleus}{coda}"
    if onset == "w":
        if nucleus in ("i", "ui"):
            return f"wei{coda}"
        if nucleus == "u":
            return f"wu{coda}"
        if nucleus == "ou":
            return f"wo{coda}"
        return f"w{nucleus}{coda}"
    if not onset:
        if nucleus == "i":
            return f"yi{coda}"
        if nucleus == "u":
            return f"wu{coda}"
        if nucleus == "ü":
            return f"yu{coda}"
        return f"{nucleus}{coda}"
    return f"{onset}{nucleus}{coda}"


def parse_pinyin_syllable(py: str) -> Syllable:
    s = py.strip().lower().replace("v", "ü")
    onset = ""
    for ini in _PINYIN_INITIALS:
        if s.startswith(ini):
            onset = ini
            break
    final = s[len(onset):]
    if final.endswith("ng"):
        return Syllable(onset=onset, nucleus=final[:-2], coda="ng")
    if final.endswith("n"):
        return Syllable(onset=onset, nucleus=final[:-1], coda="n")
    return Syllable(onset=onset, nucleus=final or s, coda="")


def _emit_cluster_syllable(out: list[Syllable], phone: str) -> None:
    onset = _ONSET.get(phone)
    if onset:
        out.append(Syllable(onset=onset, nucleus=_epenthetic_vowel(phone), coda=""))


def _emit_coda_syllable(out: list[Syllable], phone: str) -> None:
    spelled = _CODA_SYLLABLE.get(phone)
    if spelled:
        out.append(parse_pinyin_syllable(spelled))
        return
    onset = _ONSET.get(phone)
    if onset:
        out.append(Syllable(onset=onset, nucleus=_epenthetic_vowel(phone), coda=""))


def phones_to_syllables(phones: list[str]) -> list[Syllable]:
    out: list[Syllable] = []
    i = 0
    n = len(phones)
    while i < n:
        cluster: list[str] = []
        while i < n and phones[i] not in _VOWELS:
            cluster.append(phones[i])
            i += 1
        if i >= n:
            for p in cluster:
                _emit_coda_syllable(out, p)
            break
        nucleus_phone = phones[i]
        i += 1
        j = i
        while j < n and phones[j] not in _VOWELS:
            j += 1
        after = phones[i:j]
        has_next_vowel = j < n

        last = cluster[-1] if cluster else None
        glide = _GLIDE.get(nucleus_phone) if (last in ("Y", "W") and len(cluster) >= 2) else None
        if glide:
            out.append(Syllable(onset=_ONSET.get(cluster[-2], ""), nucleus=glide, coda=""))
        else:
            for p in cluster[:-1]:
                _emit_cluster_syllable(out, p)
            onset = _ONSET.get(last, "") if last else ""
            out.append(Syllable(onset=onset, nucleus=_NUCLEUS.get(nucleus_phone, "e"), coda=""))

        if has_next_vowel:
            continue
        for p in after:
            if p == "NG":
                out[-1].coda = "ng"
            elif p in ("N", "M"):
                out[-1].coda = "m" if p == "M" else "n"
            elif p == "R":
                out[-1].coda = "r"
            else:
                _emit_coda_syllable(out, p)
        i = j
    return out


def is_known_word(word: str) -> bool:
    key = _RE_NON_ALPHA.sub("", word.lower())
    if not key:
        return False
    return key in _load_dict()


def grapheme_to_phones(word: str) -> list[str]:
    w = _RE_NON_ALPHA.sub("", word.lower())
    if not w:
        return []
    if len(w) > 3 and _RE_SILENT_E.search(w):
        w = w[:-1]
    digraphs: dict[str, list[str]] = {
        "sh": ["SH"], "ch": ["CH"], "th": ["TH"], "ph": ["F"], "wh": ["W"], "gh": ["G"],
        "ck": ["K"], "ng": ["NG"], "qu": ["K", "W"], "oo": ["UW"], "ee": ["IY"],
        "ea": ["IY"], "ou": ["OW"], "ow": ["OW"], "oi": ["OY"], "oy": ["OY"],
        "ai": ["EY"], "ay": ["EY"], "au": ["AO"], "aw": ["AO"], "ie": ["IY"], "ei": ["EY"],
        "oa": ["OW"], "oe": ["OW"], "ue": ["UW"], "ew": ["UW"],
    }
    single: dict[str, str] = {
        "b": "B", "d": "D", "f": "F", "g": "G", "h": "HH", "j": "JH", "k": "K", "l": "L",
        "m": "M", "n": "N", "p": "P", "r": "R", "s": "S", "t": "T", "v": "V", "w": "W", "z": "Z",
    }
    vowels: dict[str, str] = {"a": "AE", "e": "EH", "i": "IH", "o": "AA", "u": "AH"}
    out: list[str] = []
    i = 0
    while i < len(w):
        two = w[i:i + 2]
        if two in digraphs:
            out.extend(digraphs[two])
            i += 2
            continue
        ch = w[i]
        if ch in vowels:
            out.append(vowels[ch])
        elif ch == "y":
            out.append("IY" if i == len(w) - 1 else "Y")
        elif ch == "c":
            nxt = w[i + 1] if i + 1 < len(w) else ""
            out.append("S" if nxt in "eiy" else "K")
        elif ch == "q":
            out.append("K")
        elif ch == "x":
            out.extend(["K", "S"])
        elif ch in single:
            out.append(single[ch])
        i += 1
    return out if out else ["AH"]


def word_phones(word: str) -> list[str] | None:
    key = _RE_NON_ALPHA.sub("", word.lower())
    if not key:
        return None
    if key in _phones_cache:
        _phones_cache.move_to_end(key)
        return _phones_cache[key]
    d = _load_dict()
    stem = _RE_NON_ALPHA.sub("", _RE_POSSESSIVE.sub("", word.lower()))
    entries = d.get(key) or (d.get(stem) if stem and stem != key else None)
    phones = normalize_phones(entries[0]) if entries else grapheme_to_phones(key)
    _phones_cache[key] = phones
    if len(_phones_cache) > _PHONES_CACHE_MAX:
        _phones_cache.popitem(last=False)
    return phones


def english_words_syllables(text: str) -> list[list[Syllable]]:
    words = _RE_EN_WORD.findall(text)
    out: list[list[Syllable]] = []
    for w in words:
        phones = word_phones(w)
        if phones:
            out.append(phones_to_syllables(phones))
    return out
