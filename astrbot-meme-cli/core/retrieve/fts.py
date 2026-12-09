"""FTS5 BM25 retrieval."""

from __future__ import annotations

import re
import sqlite3

from ..tokenize import segment

_PUNCT_ONLY = re.compile(r"^[\W_]+$")
_FUNC_WORDS = frozenset({
    "的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "是", "在", "有", "和", "与", "或",
    "就", "都", "也", "还", "很", "太", "真", "这", "那", "我", "你", "他", "她", "它", "们",
})


def _keep_token(tok: str) -> bool:
    t = tok.strip()
    if not t:
        return False
    return not _PUNCT_ONLY.match(t)


def build_match_query(query: str) -> str:
    terms = [t for t in segment(query) if _keep_token(t) and t not in _FUNC_WORDS]
    if not terms:
        terms = [query.strip()]
    phrases = [f'"{t.replace(chr(34), chr(34) * 2)}"' for t in terms if t.strip()]
    return " OR ".join(phrases)


def search_fts(conn: sqlite3.Connection, query: str, top: int = 8) -> list[tuple[str, float]]:
    mq = build_match_query(query)
    if not mq:
        return []
    rows = conn.execute(
        "SELECT meme_id, bm25(memes_fts) AS rank FROM memes_fts "
        "WHERE memes_fts MATCH ? ORDER BY rank LIMIT ?",
        (mq, top * 2),
    ).fetchall()
    return [(str(r["meme_id"]), -float(r["rank"])) for r in rows[:top]]
