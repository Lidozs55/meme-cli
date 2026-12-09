"""Phrase, copy, and skeleton candidate extraction from round comments."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from ..models import UsageSample
from ..tokenize import segment

_RE_CLEAN = re.compile(r"https?://\S+|\[[^\[\]\r\n]{1,64}\]|@[^\s@：:，,。！？~]{1,30}")
_RE_PUNCT_SPLIT = re.compile(r"[，,。！？!?；;：:\s\r\n、（）()【】《》\"'“”‘’~～…·—\-]+")
_RE_VALID_PHRASE = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaffA-Za-z0-9]+$")
_RE_PURE_NUM = re.compile(r"^[0-9]+$")

_STOPWORDS = frozenset({
    "的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "是", "在", "有", "和", "与", "或",
    "就", "都", "也", "还", "很", "太", "真", "这", "那", "我", "你", "他", "她", "它", "们",
    "一个", "什么", "怎么", "为什么", "不是", "没有", "可以", "这个", "那个", "觉得", "真的",
    "哈哈", "哈哈哈", "哈哈哈哈", "确实", "但是", "因为", "所以", "如果", "虽然", "不过",
    "就是", "已经", "现在", "时候", "东西", "问题", "视频", "评论", "up主", "UP主", "感觉",
    "知道", "应该", "可能", "还是", "或者", "其实", "直接", "自己", "大家", "一下", "一点",
})


@dataclass(slots=True)
class ExtractedCandidate:
    head: str
    channel: str  # 'phrase' | 'copy'
    kind_guess: str
    count: int = 0
    aids: set[int] = field(default_factory=set)
    usages: list[UsageSample] = field(default_factory=list)


def normalize_clause(text: str) -> str:
    return _RE_CLEAN.sub(" ", text).strip()


def extract_round_candidates(
    comments: list[dict],
    min_count: int = 3,
    min_videos: int = 2,
) -> list[ExtractedCandidate]:
    """Extract recurring phrase and copy candidates from round comments."""
    bucket: dict[tuple[str, str], ExtractedCandidate] = {}

    for c in comments:
        raw = str(c.get("message", "")).strip()
        if not raw or len(raw) < 2:
            continue
        aid = int(c.get("oid", 0))
        sample = UsageSample(
            text=raw[:200],
            aid=aid,
            rpid=int(c.get("rpid", 0)),
            root=int(c.get("root", 0)),
            parent=int(c.get("parent", 0)),
            mid=int(c.get("mid", 0)),
            ctime=int(c.get("ctime", 0)),
        )
        cleaned = normalize_clause(raw)
        if not cleaned:
            continue

        seen_in_comment: set[tuple[str, str]] = set()
        # Whole short-sentence copy channel (4-24 chars)
        if 4 <= len(cleaned) <= 24 and not _RE_PURE_NUM.match(cleaned):
            key = (cleaned, "copy")
            if key not in seen_in_comment:
                seen_in_comment.add(key)
                ec = bucket.setdefault(key, ExtractedCandidate(head=cleaned, channel="copy", kind_guess="word"))
                ec.count += 1
                ec.aids.add(aid)
                if len(ec.usages) < 12:
                    ec.usages.append(sample)

        # Phrase n-grams (1-3 tokens, 2-10 chars)
        for clause in _RE_PUNCT_SPLIT.split(cleaned):
            if len(clause) < 2:
                continue
            toks = [t for t in segment(clause) if t.strip()]
            nt = len(toks)
            for i in range(nt):
                for span in (1, 2, 3):
                    if i + span > nt:
                        break
                    phrase = "".join(toks[i:i + span])
                    if not (2 <= len(phrase) <= 10):
                        continue
                    if phrase in _STOPWORDS or _RE_PURE_NUM.match(phrase):
                        continue
                    if not _RE_VALID_PHRASE.match(phrase):
                        continue
                    key = (phrase, "phrase")
                    if key in seen_in_comment:
                        continue
                    seen_in_comment.add(key)
                    ec = bucket.setdefault(key, ExtractedCandidate(head=phrase, channel="phrase", kind_guess="word"))
                    ec.count += 1
                    ec.aids.add(aid)
                    if len(ec.usages) < 12:
                        ec.usages.append(sample)

    out = [
        ec
        for ec in bucket.values()
        if ec.count >= min_count and len(ec.aids) >= min_videos
    ]
    out.sort(key=lambda e: (-len(e.aids), -e.count, e.head))
    return out[:200]
