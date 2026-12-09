"""Matcher validation and compile-time phonetic reading precomputation."""

from __future__ import annotations

import re

from ..errors import MatcherError
from ..match.units import compile_literal, compile_skeleton, extract_target_readings
from ..models import InteractionSide, MatcherSpec
from ..phonetic.pinyin import parse_override_reading

VALID_SLOTS = frozenset({"<num>", "<ent>", "<emo>", "<url>", "<at>", "<any>"})
_RE_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_RE_PY = re.compile(r"^[a-zü]+$")


def _literal_count(tokens: list[str]) -> int:
    return sum(1 for t in tokens if t.strip() and not (t.startswith("<") and t.endswith(">")))


def _clean(xs: list[str] | None) -> list[str]:
    return [t.strip() for t in (xs or []) if t and t.strip()]


def _validate_side(side: InteractionSide | None, label: str) -> InteractionSide:
    if side is None:
        raise MatcherError(f"interaction 的 {label} 不能为空")
    lex = _clean(side.lex)
    skel = _clean(side.skel)
    if not lex and _literal_count(skel) < 1:
        raise MatcherError(f"interaction 的 {label} 需要非空且含字面的 lex 或 skel")
    for t in skel:
        if t.startswith("<") and t not in VALID_SLOTS:
            raise MatcherError(f"未知槽位 {t}")
    if skel:
        compile_skeleton(skel)
    for t in lex:
        compile_literal(t)
    return InteractionSide(lex=lex, skel=skel)


def _validate_phonetic(phonetic: dict[str, list[str]] | None) -> None:
    if not phonetic:
        return
    for key, values in phonetic.items():
        if not key.strip():
            raise MatcherError("matcher.phonetic 含空片段")
        if not isinstance(values, list) or not values:
            raise MatcherError(f'matcher.phonetic["{key}"] 需要非空读音数组')
        han_count = sum(1 for ch in key if _RE_HAN.match(ch))
        if han_count != len(values):
            raise MatcherError(
                f'matcher.phonetic["{key}"] 读音数 {len(values)} 与汉字数 {han_count} 不一致'
            )
        for v in values:
            py, tone = parse_override_reading(v)
            if not py or not _RE_PY.match(py):
                raise MatcherError(
                    f'matcher.phonetic["{key}"] 含非法读音 "{v}"（用数字声调 "mao2" 或注音符号 "māo"）'
                )
            if tone is not None and not (0 <= tone <= 4):
                raise MatcherError(f'matcher.phonetic["{key}"] 声调越界 "{v}"（0-4）')


def validate_and_compile(spec: MatcherSpec) -> MatcherSpec:
    if not spec.patterns:
        raise MatcherError("patterns 为空")
    if spec.phonetic_strength is not None and not (0.0 <= spec.phonetic_strength <= 1.0):
        raise MatcherError("matcher.phonetic_strength 必须在 [0, 1]")
    if any(not s.strip() for s in spec.exclude_surface):
        raise MatcherError("matcher.exclude_surface 含空串")
    _validate_phonetic(spec.phonetic)

    compiled_readings: dict[str, list[str]] = {}

    def _record_literal(text: str) -> None:
        r = extract_target_readings(text, spec.phonetic)
        if r and all(r):
            compiled_readings[text] = r

    for p in spec.patterns:
        if p.kind == "lex":
            p.terms = _clean(p.terms)
            if not p.terms:
                raise MatcherError("lex 模式缺少非空 terms")
            for t in p.terms:
                compile_literal(t, spec.phonetic)
                _record_literal(t)
        elif p.kind == "skeleton":
            p.tokens = _clean(p.tokens)
            if not p.tokens:
                raise MatcherError("skeleton 模式缺少 tokens")
            if _literal_count(p.tokens) < 1:
                raise MatcherError("skeleton 模式需至少一个字面 token（纯槽位会匹配一切）")
            for t in p.tokens:
                if t.startswith("<") and t not in VALID_SLOTS:
                    raise MatcherError(f"未知槽位 {t}")
            compile_skeleton(p.tokens, spec.phonetic)
            for t in p.tokens:
                if not (t.startswith("<") and t.endswith(">")):
                    _record_literal(t)
        elif p.kind == "interaction":
            p.trigger = _validate_side(p.trigger, "trigger")
            p.response = _validate_side(p.response, "response")
            for side in (p.trigger, p.response):
                for t in side.lex or ():
                    _record_literal(t)
                for t in side.skel or ():
                    if not (t.startswith("<") and t.endswith(">")):
                        _record_literal(t)
        else:
            raise MatcherError(f"未知模式类型 {p.kind}")

    spec.compiled_readings = compiled_readings if compiled_readings else None
    for f in [*spec.constraints.forbid_context, *spec.constraints.require_context]:
        if not f.strip():
            raise MatcherError("约束词表含空串")
    return spec
