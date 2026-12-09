"""AstrBot native message segment extraction, platform-prefixed group isolation, and async batch collector."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from typing import Any, Sequence

try:
    from ..core.lake import IngestGroupMessage, ingest_group_messages
except ImportError:
    from core.lake import IngestGroupMessage, ingest_group_messages

logger = logging.getLogger(__name__)


def get_platform_id(event: Any) -> str:
    """Resolve stable platform adapter identifier from an AstrMessageEvent."""
    for attr in ("get_platform_name", "get_platform_id"):
        fn = getattr(event, attr, None)
        if callable(fn):
            val = fn()
            if val:
                return str(val)
    meta = getattr(event, "platform_meta", None)
    if meta is not None:
        name = getattr(meta, "name", None) or getattr(meta, "id", None)
        if name:
            return str(name)
    return "astrbot"


def get_group_id(event: Any) -> str:
    """Use event.get_group_id() directly — never parse unified_msg_origin (safe under unique_session)."""
    fn = getattr(event, "get_group_id", None)
    if callable(fn):
        gid = fn()
        if gid:
            return str(gid)
    msg_obj = getattr(event, "message_obj", None)
    if msg_obj is not None:
        gid = getattr(msg_obj, "group_id", "")
        if gid:
            return str(gid)
    return ""


def make_group_key(event: Any) -> str | None:
    """Return '<platform>:<group_id>' for group messages, or None for private messages."""
    gid = get_group_id(event)
    if not gid:
        return None
    return f"{get_platform_id(event)}:{gid}"


def is_group_allowed(event: Any, allow_list: Sequence[str] | None) -> bool:
    """Empty allow_list means all groups allowed; matches either '<platform>:<gid>' or raw '<gid>'."""
    gid = get_group_id(event)
    if not gid:
        return False
    if not allow_list:
        return True
    cleaned = {str(x).strip() for x in allow_list if str(x).strip()}
    if not cleaned:
        return True
    key = f"{get_platform_id(event)}:{gid}"
    return key in cleaned or gid in cleaned


def extract_plain_and_quote(event: Any) -> tuple[str, str]:
    """
    Extract plain text and quoted/reply text directly from AstrBot's structured message chain
    (message_obj.message) without regex stripping.
    """
    msg_obj = getattr(event, "message_obj", None)
    chain = getattr(msg_obj, "message", None) if msg_obj is not None else None
    plain_parts: list[str] = []
    quote_parts: list[str] = []

    if isinstance(chain, list) and chain:
        for seg in chain:
            cls_name = type(seg).__name__.lower()
            if cls_name == "plain":
                txt = getattr(seg, "text", "")
                if txt:
                    plain_parts.append(str(txt))
            elif cls_name == "reply":
                # AstrBot Reply component may expose message_str or chain
                q_str = getattr(seg, "message_str", "")
                if q_str:
                    quote_parts.append(str(q_str).strip())
                else:
                    sub_chain = getattr(seg, "chain", None)
                    if isinstance(sub_chain, list):
                        sub_txt = "".join(
                            str(getattr(c, "text", ""))
                            for c in sub_chain
                            if type(c).__name__.lower() == "plain"
                        ).strip()
                        if sub_txt:
                            quote_parts.append(sub_txt)
    else:
        fallback = getattr(event, "message_str", "") or (
            getattr(msg_obj, "message_str", "") if msg_obj is not None else ""
        )
        if fallback:
            plain_parts.append(str(fallback))

    return "".join(plain_parts).strip(), " ".join(quote_parts).strip()


def event_to_ingest_message(event: Any) -> IngestGroupMessage | None:
    group_key = make_group_key(event)
    if not group_key:
        return None
    text, _ = extract_plain_and_quote(event)
    if not text:
        return None
    msg_obj = getattr(event, "message_obj", None)
    raw_mid = str(getattr(msg_obj, "message_id", "") or "")
    ts_raw = getattr(msg_obj, "timestamp", None)
    ts_ms = int(ts_raw * 1000) if isinstance(ts_raw, (int, float)) and ts_raw < 10_000_000_000 else (
        int(ts_raw) if isinstance(ts_raw, (int, float)) else int(time.time() * 1000)
    )
    sender_fn = getattr(event, "get_sender_id", None)
    sender_id = str(sender_fn() if callable(sender_fn) else "")
    if not sender_id and msg_obj is not None:
        sender_obj = getattr(msg_obj, "sender", None)
        sender_id = str(getattr(sender_obj, "user_id", "") or "unknown")
    sender_name_fn = getattr(event, "get_sender_name", None)
    sender_name = str(sender_name_fn() if callable(sender_name_fn) else "") or None
    msg_id = f"{group_key}:{raw_mid}" if raw_mid else f"{group_key}:{sender_id}:{ts_ms}:{hash(text)}"
    return IngestGroupMessage(
        msg_id=msg_id,
        group=group_key,
        group_name=group_key,
        sender=f"{get_platform_id(event)}:{sender_id}",
        sender_name=sender_name,
        content=text,
        ts_ms=ts_ms,
    )


class CollectBuffer:
    """Async batching buffer writing group messages directly into SQLite lake."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        db_lock: asyncio.Lock,
        flush_size: int = 200,
        flush_interval_sec: float = 30.0,
    ) -> None:
        self._conn = conn
        self._db_lock = db_lock
        self._flush_size = max(1, int(flush_size))
        self._flush_interval = max(1.0, float(flush_interval_sec))
        self._queue: list[IngestGroupMessage] = []
        self._timer_task: asyncio.Task[None] | None = None
        self._flushing = False

    @property
    def pending_count(self) -> int:
        return len(self._queue)

    def push(self, msg: IngestGroupMessage) -> None:
        if not msg.msg_id or not msg.group or not msg.content.strip():
            return
        self._queue.append(msg)
        if len(self._queue) >= self._flush_size:
            self._schedule_flush_now()
            return
        if self._timer_task is None or self._timer_task.done():
            try:
                loop = asyncio.get_running_loop()
                self._timer_task = loop.create_task(self._delayed_flush())
            except RuntimeError:
                pass

    def _schedule_flush_now(self) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.flush())
        except RuntimeError:
            pass

    async def _delayed_flush(self) -> None:
        try:
            await asyncio.sleep(self._flush_interval)
            await self.flush()
        except asyncio.CancelledError:
            pass

    async def flush(self) -> dict[str, int]:
        if self._flushing or not self._queue:
            return {"inserted": 0, "duplicates": 0}
        self._flushing = True
        batch = self._queue[:]
        self._queue.clear()
        try:
            async with self._db_lock:
                res = await asyncio.to_thread(ingest_group_messages, self._conn, batch, "chat")
            if res["inserted"] > 0:
                logger.info(
                    "[meme-collect] 群聊入池 %d 条（重复跳过 %d）",
                    res["inserted"],
                    res["duplicates"],
                )
            return res
        except Exception as exc:
            logger.warning("[meme-collect] flush 失败丢弃 %d 条：%s", len(batch), exc)
            return {"inserted": 0, "duplicates": 0}
        finally:
            self._flushing = False
            if len(self._queue) >= self._flush_size:
                self._schedule_flush_now()

    async def dispose(self) -> None:
        if self._timer_task is not None and not self._timer_task.done():
            self._timer_task.cancel()
            try:
                await self._timer_task
            except asyncio.CancelledError:
                pass
            self._timer_task = None
        await self.flush()
