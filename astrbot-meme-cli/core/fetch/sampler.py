"""Incremental Bilibili sampler persisting videos, comments, and image pHashes to SQLite lake."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field

from ..db import tx
from ..detect.imgphash import phash_bytes
from ..models import now_iso
from .bilibili import BiliClient
from .http import BiliSession

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class FetchResult:
    new_videos: int = 0
    new_comments: int = 0
    new_images: int = 0
    degraded: bool = False
    hot_keywords: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


async def run_fetch(
    conn: sqlite3.Connection,
    round_id: int,
    sessdata: str = "",
    max_videos: int = 12,
    fetch_images: bool = False,
) -> FetchResult:
    """Fetch popular videos and top comments into SQLite lake; degrades gracefully on errors."""
    res = FetchResult()
    now = now_iso()
    try:
        async with BiliSession(sessdata=sessdata) as session:
            client = BiliClient(session)
            try:
                res.hot_keywords = [k for k in await client.hot_keywords() if k]
            except Exception as exc:
                res.errors.append(f"hot_keywords: {exc}")

            try:
                videos = await client.popular(pn=1, ps=max_videos)
            except Exception as exc:
                res.degraded = True
                res.errors.append(f"popular: {exc}")
                return res

            for v in videos[:max_videos]:
                aid = int(v.get("aid") or 0)
                if not aid:
                    continue
                owner = v.get("owner") or {}
                stat = v.get("stat") or {}
                with tx(conn):
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO lake_videos"
                        "(aid,bvid,title,rid,up_mid,up_name,pubdate,reply_count,fetched_at,source,round_id) "
                        "VALUES(?,?,?,?,?,?,?,?,?,'popular',?)",
                        (
                            aid,
                            v.get("bvid"),
                            str(v.get("title") or ""),
                            int(v.get("tid") or 0),
                            int(owner.get("mid") or 0),
                            str(owner.get("name") or ""),
                            int(v.get("pubdate") or 0),
                            int(stat.get("reply") or 0),
                            now,
                            round_id,
                        ),
                    )
                    if cur.rowcount > 0:
                        res.new_videos += 1

                try:
                    reps = await client.replies(aid)
                except Exception as exc:
                    res.errors.append(f"replies({aid}): {exc}")
                    continue

                with tx(conn):
                    for r in reps:
                        rpid = int(r.get("rpid") or 0)
                        content = r.get("content") or {}
                        msg = str(content.get("message") or "").strip()
                        if not rpid or not msg:
                            continue
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO lake_comments"
                            "(rpid,oid,root,parent,mid,message,ctime,likes,fetched_at,round_id) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (
                                rpid,
                                aid,
                                int(r.get("root") or 0),
                                int(r.get("parent") or 0),
                                int(r.get("mid") or 0),
                                msg,
                                int(r.get("ctime") or 0),
                                int(r.get("like") or 0),
                                now,
                                round_id,
                            ),
                        )
                        if cur.rowcount > 0:
                            res.new_comments += 1
                        if fetch_images:
                            for pic in content.get("pictures") or []:
                                img_url = str(pic.get("img_src") or "").strip()
                                if not img_url:
                                    continue
                                try:
                                    raw_img = await session.get_bytes(img_url)
                                    ph = phash_bytes(raw_img)
                                except Exception:
                                    ph = None
                                icur = conn.execute(
                                    "INSERT OR IGNORE INTO lake_comment_images"
                                    "(rpid,url,phash,width,height,round_id) VALUES(?,?,?,?,?,?)",
                                    (
                                        rpid,
                                        img_url,
                                        ph,
                                        int(pic.get("img_width") or 0),
                                        int(pic.get("img_height") or 0),
                                        round_id,
                                    ),
                                )
                                if icur.rowcount > 0:
                                    res.new_images += 1
    except Exception as exc:
        logger.warning("Bilibili fetch degraded: %s", exc)
        res.degraded = True
        res.errors.append(str(exc))
    return res
