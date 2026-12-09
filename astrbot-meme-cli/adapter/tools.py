"""Read-only LLM tool implementations exposed to group chats."""

from __future__ import annotations

import sqlite3
from typing import Sequence

try:
    from ..core import entries as entry_mod
    from ..core.match.pipeline import PhoneticOptions, lookup
    from ..core.render import cards
    from ..core.retrieve.fuse import hybrid_search
except ImportError:
    from core import entries as entry_mod
    from core.match.pipeline import PhoneticOptions, lookup
    from core.render import cards
    from core.retrieve.fuse import hybrid_search


def run_meme_lookup(
    conn: sqlite3.Connection,
    text: str,
    ctx_lines: Sequence[str] | None = None,
    phonetic_strength: float | None = None,
) -> str:
    """Lookup memes in a message using 4-Tier matching and return rendered cards."""
    cleaned = text.strip()
    if not cleaned:
        return "未提供待查文本。"
    hits = lookup(
        conn,
        cleaned,
        ctx_lines=list(ctx_lines) if ctx_lines else None,
        phonetic=PhoneticOptions(config=phonetic_strength),
    )
    if not hits:
        return f"未在梗库中识别到已知梗：{cleaned}"
    parts: list[str] = []
    for h in hits[:5]:
        meme = entry_mod.get(conn, h.meme_id)
        if meme is None:
            continue
        card_txt, _ = cards.card(meme)
        parts.append(f"命中「{h.excerpt}」（tier {h.tier}/{h.method}, 置信度 {h.confidence:.2f}）\n{card_txt}")
    return "\n\n".join(parts) if parts else f"未在梗库中识别到已知梗：{cleaned}"


def run_meme_search(
    conn: sqlite3.Connection,
    query: str,
    top: int = 5,
    include_archived: bool = False,
) -> str:
    """Fuzzy search the meme encyclopedia by description, keywords, or aliases."""
    cleaned = query.strip()
    if not cleaned:
        return "未提供检索关键词。"
    results = hybrid_search(conn, cleaned, top=max(1, min(int(top), 15)), include_archived=include_archived)
    if not results:
        return f"梗库中未检索到与「{cleaned}」相关的词条。"
    lines = [f"检索到 {len(results)} 条相关梗："]
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r.brief}")
    return "\n".join(lines)
