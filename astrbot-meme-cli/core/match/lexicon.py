"""Tier 1 lexicon matcher and positional/contextual constraint DSL."""

from __future__ import annotations

from dataclasses import dataclass

from ..models import Constraints
from ..tokenize import segment

_SENT_END = "。！？!?…~\n"
_SENT_SEP = _SENT_END + "，,；;、：: "
_GLUE_BEFORE = frozenset("真太最更还好就是都也不很蛮贼巨直接")
_GLUE_AFTER = frozenset("了的吧啊呢嘛哦呀")


@dataclass(slots=True)
class LexHit:
    start: int
    end: int
    term: str


def token_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    for tok in segment(text):
        end = pos + len(tok)
        spans.append((pos, end))
        pos = end
    return spans


def _inside_longer_word(
    text: str,
    spans: list[tuple[int, int]],
    start: int,
    end: int,
) -> bool:
    for ts, te in spans:
        if te <= start or ts >= end:
            continue
        if ts < start:
            prefix = text[ts:start]
            if any(ch not in _GLUE_BEFORE for ch in prefix):
                return True
        if te > end:
            suffix = text[end:te]
            if any(ch not in _GLUE_AFTER for ch in suffix):
                return True
    return False


def check_constraints(
    text: str,
    start: int,
    end: int,
    cons: Constraints,
    spans: list[tuple[int, int]] | None = None,
    term: str = "",
) -> bool:
    before = text[max(0, start - 1):start]
    after = text[end:end + 1]
    if cons.forbid_inner and _inside_longer_word(
        text, spans if spans is not None else token_spans(text), start, end
    ):
        return False

    pos_ok: list[bool] = []
    if cons.standalone:
        b_ok = (not before) or (before in _SENT_SEP) or (before in _GLUE_BEFORE)
        a_ok = (not after) or (after in _SENT_SEP) or (after in _GLUE_AFTER)
        pos_ok.append(b_ok and a_ok)
    if cons.sentence_final:
        pos_ok.append((not after) or (after in _SENT_END))
    if pos_ok and not any(pos_ok):
        return False

    if cons.forbid_context or cons.require_context:
        w = cons.context_window
        before_win = text[max(0, start - w):start]
        after_win = text[end:end + w]
        for f in cons.forbid_context:
            probe = f.replace(term, "") if (term and term in f) else f
            if not probe:
                continue
            if probe in before_win or probe in after_win:
                return False
        if cons.require_context:
            required = any(
                r and (r in before_win or r in after_win) for r in cons.require_context
            )
            if not required:
                return False
    return True


def find_terms(
    text: str,
    terms: list[str],
    cons: Constraints,
    spans: list[tuple[int, int]] | None = None,
) -> LexHit | None:
    use_spans = (spans if spans is not None else token_spans(text)) if cons.forbid_inner else None
    for term in sorted(terms, key=len, reverse=True):
        if not term:
            continue
        start = text.find(term)
        while start != -1:
            end = start + len(term)
            if check_constraints(text, start, end, cons, use_spans, term):
                return LexHit(start=start, end=end, term=term)
            start = text.find(term, start + 1)
    return None


def contains_any(text: str, terms: list[str]) -> bool:
    return any(t and t in text for t in terms)
