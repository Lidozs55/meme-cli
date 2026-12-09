"""Chinese word segmentation facade backed by jieba with regex fallback."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

try:
    import jieba
    import jieba.posseg as _pseg

    jieba.setLogLevel(logging.WARNING)
    _HAS_JIEBA = True
except ImportError:  # pragma: no cover
    jieba = None
    _pseg = None
    _HAS_JIEBA = False

_FALLBACK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+|[A-Za-z0-9]+|\s+|.")


@dataclass(slots=True)
class TaggedToken:
    word: str
    tag: str


def segment(text: str) -> list[str]:
    """Exact mode segmentation (HMM=True, matching @node-rs/jieba cut(text, true))."""
    if not text:
        return []
    if _HAS_JIEBA and jieba is not None:
        return list(jieba.cut(text, HMM=True))
    return _FALLBACK_RE.findall(text)


def segment_tagged(text: str) -> list[TaggedToken]:
    """POS-tagged segmentation (matching jieba.posseg.lcut)."""
    if not text:
        return []
    if _HAS_JIEBA and _pseg is not None:
        return [TaggedToken(word=w, tag=t) for w, t in _pseg.cut(text, HMM=True)]
    return [TaggedToken(word=w, tag="x") for w in _FALLBACK_RE.findall(text)]
