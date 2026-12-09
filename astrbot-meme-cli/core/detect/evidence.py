"""Evidence key normalization for exact ban/allow matching."""

from __future__ import annotations

import re

_RE_WS = re.compile(r"\s+")


def ban_key(head: str) -> str:
    """Normalize a candidate head for exact cross-channel ban/allow."""
    s = _RE_WS.sub(" ", head.strip()).lower()
    return s
