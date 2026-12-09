"""Bilibili popular feed, comments, and trending search API wrappers."""

from __future__ import annotations

from typing import Any

from .http import BiliSession
from .wbi import WbiSigner


class BiliClient:
    def __init__(self, session: BiliSession) -> None:
        self.session = session
        self.signer = WbiSigner(session)

    async def popular(self, pn: int = 1, ps: int = 20) -> list[dict[str, Any]]:
        data = await self.session.get_json(
            "https://api.bilibili.com/x/web-interface/popular",
            params={"pn": pn, "ps": ps},
        )
        return list(data.get("list") or [])

    async def hot_keywords(self, limit: int = 15) -> list[str]:
        data = await self.session.get_json(
            "https://api.bilibili.com/x/web-interface/wbi/search/square",
            params=await self.signer.sign({"limit": limit}),
        )
        items = (data.get("trending") or {}).get("list") or []
        return [str(it.get("keyword") or it.get("show_name") or "").strip() for it in items if it]

    async def replies(self, aid: int, mode: int = 3, ps: int = 20) -> list[dict[str, Any]]:
        params = await self.signer.sign({"oid": aid, "type": 1, "mode": mode, "ps": ps})
        data = await self.session.get_json("https://api.bilibili.com/x/v2/reply/wbi/main", params=params)
        out: list[dict[str, Any]] = []
        for r in data.get("replies") or []:
            out.append(r)
            for sub in r.get("replies") or []:
                out.append(sub)
        return out
