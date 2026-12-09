"""Bilibili WBI request signing (mixin key permutation + MD5)."""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any
from urllib.parse import urlencode

from .http import BiliSession

_MIXIN_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
)
_RE_WBI_STRIP = re.compile(r"[!'()*]")


def compute_mixin_key(img_url: str, sub_url: str) -> str:
    def _stem(u: str) -> str:
        tail = u.rsplit("/", 1)[-1]
        return tail.split(".", 1)[0]

    raw = _stem(img_url) + _stem(sub_url)
    return "".join(raw[i] for i in _MIXIN_TAB if i < len(raw))[:32]


class WbiSigner:
    def __init__(self, session: BiliSession) -> None:
        self._session = session
        self._mixin: str | None = None

    async def _load(self) -> None:
        if self._mixin is not None:
            return
        data = await self._session.get_json("https://api.bilibili.com/x/web-interface/nav")
        wbi = data.get("wbi_img") or {}
        self._mixin = compute_mixin_key(str(wbi.get("img_url", "")), str(wbi.get("sub_url", "")))

    async def sign(self, params: dict[str, Any]) -> dict[str, str]:
        await self._load()
        cleaned: dict[str, str] = {}
        for k, v in params.items():
            if v is None:
                continue
            cleaned[k] = _RE_WBI_STRIP.sub("", str(v))
        cleaned["wts"] = str(int(time.time()))
        qs = urlencode(sorted(cleaned.items()))
        w_rid = hashlib.md5((qs + (self._mixin or "")).encode("utf-8")).hexdigest()
        return {**cleaned, "w_rid": w_rid}
