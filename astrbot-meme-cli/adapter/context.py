"""Per-group 10-message ring buffer and auto-lookup context injector."""

from __future__ import annotations

import sqlite3
from collections import deque
from typing import Sequence

try:
    from ..core import entries as entry_mod
    from ..core.match.pipeline import PhoneticOptions, lookup
    from ..core.render import cards
except ImportError:
    from core import entries as entry_mod
    from core.match.pipeline import PhoneticOptions, lookup
    from core.render import cards


class GroupContextBuffer:
    """Maintains the last N plain messages per '<platform>:<group_id>' for Tier 3 interaction memes."""

    def __init__(self, maxlen: int = 10) -> None:
        self._maxlen = max(2, int(maxlen))
        self._buffers: dict[str, deque[str]] = {}

    def push(self, group_key: str, text: str) -> None:
        cleaned = text.strip()
        if not group_key or not cleaned:
            return
        buf = self._buffers.get(group_key)
        if buf is None:
            buf = deque(maxlen=self._maxlen)
            self._buffers[group_key] = buf
        buf.append(cleaned)

    def recent(self, group_key: str) -> list[str]:
        buf = self._buffers.get(group_key)
        return list(buf) if buf else []

    def context_for(self, group_key: str | None, current_text: str, quote_text: str = "") -> list[str]:
        lines: list[str] = []
        if group_key:
            lines.extend(self.recent(group_key))
        if quote_text and quote_text not in lines[-2:]:
            lines.append(quote_text)
        cur = current_text.strip()
        if cur and (not lines or lines[-1] != cur):
            lines.append(cur)
        return lines[-self._maxlen:]


def build_auto_lookup_injection(
    conn: sqlite3.Connection,
    text: str,
    ctx_lines: Sequence[str] | None = None,
    phonetic_strength: float | None = None,
    max_cards: int = 3,
) -> str | None:
    """Run 4-Tier lookup and format compact meme cards for LLM context injection."""
    query = text.strip()
    if not query:
        return None
    hits = lookup(
        conn,
        query,
        ctx_lines=list(ctx_lines) if ctx_lines else None,
        phonetic=PhoneticOptions(config=phonetic_strength),
    )
    if not hits:
        return None
    blocks: list[str] = []
    seen: set[str] = set()
    for h in hits:
        if h.meme_id in seen:
            continue
        seen.add(h.meme_id)
        meme = entry_mod.get(conn, h.meme_id)
        if meme is None:
            continue
        card_text, _ = cards.card(meme)
        blocks.append(f"[tier {h.tier}/{h.method} conf={h.confidence:.2f}]\n{card_text}")
        if len(blocks) >= max_cards:
            break
    if not blocks:
        return None
    return "[梗百科自动识别参考——仅用于理解与自然接梗，表达前注意禁忌与攻击性]\n" + "\n\n".join(blocks)
