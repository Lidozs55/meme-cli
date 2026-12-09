"""Async HTTP session for Bilibili web APIs using httpx."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class BiliSession:
    def __init__(
        self,
        sessdata: str = "",
        timeout: float = 15.0,
        min_interval: float = 0.4,
    ) -> None:
        headers = {
            "User-Agent": _DEFAULT_UA,
            "Referer": "https://www.bilibili.com/",
            "Accept": "application/json, text/plain, */*",
        }
        cookies = {"SESSDATA": sessdata} if sessdata else None
        self._client = httpx.AsyncClient(
            headers=headers,
            cookies=cookies,
            timeout=timeout,
            follow_redirects=True,
        )
        self._min_interval = min_interval
        self._last_ts = 0.0

    async def __aenter__(self) -> BiliSession:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _throttle(self) -> None:
        if self._min_interval <= 0:
            return
        now = asyncio.get_running_loop().time()
        gap = self._min_interval - (now - self._last_ts)
        if gap > 0:
            await asyncio.sleep(gap)
        self._last_ts = asyncio.get_running_loop().time()

    async def get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        await self._throttle()
        resp = await self._client.get(url, params=params)
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, dict):
            raise RuntimeError(f"Unexpected JSON payload from {url}")
        code = body.get("code", 0)
        if code != 0:
            raise RuntimeError(f"Bilibili API error code={code}: {body.get('message', '')}")
        return body.get("data") or {}

    async def get_bytes(self, url: str) -> bytes:
        await self._throttle()
        resp = await self._client.get(url)
        resp.raise_for_status()
        return resp.content
