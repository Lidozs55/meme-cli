"""Admin command handlers and singleton background surf task manager."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Awaitable, Callable

try:
    from ..core import entries as entry_mod
    from ..core.db import kv_get
    from ..core.errors import MemeError
    from ..core.induct.inductor import add_meme, iterate_meme
    from ..core.maintenance import rebuild_phonetic_cache
    from ..core.match.pipeline import check_phonetic_engine_mismatch
    from ..core.models import InductionOutput
    from ..core.render import cards
    from ..core.surf.run import handle_allow, handle_ban, handle_check, run_surf
    from ..core.version import PHONETIC_ENGINE, SCHEMA_VERSION, VERSION
except ImportError:
    from core import entries as entry_mod
    from core.db import kv_get
    from core.errors import MemeError
    from core.induct.inductor import add_meme, iterate_meme
    from core.maintenance import rebuild_phonetic_cache
    from core.match.pipeline import check_phonetic_engine_mismatch
    from core.models import InductionOutput
    from core.render import cards
    from core.surf.run import handle_allow, handle_ban, handle_check, run_surf
    from core.version import PHONETIC_ENGINE, SCHEMA_VERSION, VERSION


def cmd_status(
    conn: sqlite3.Connection,
    db_path: str | Path,
    pending_collect: int = 0,
    surf_running: bool = False,
) -> str:
    meme_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM memes").fetchone()["c"])
    cand_active = int(
        conn.execute("SELECT COUNT(*) AS c FROM candidates WHERE state IN ('pending','triggered')").fetchone()["c"]
    )
    cand_trig = int(
        conn.execute("SELECT COUNT(*) AS c FROM candidates WHERE state='triggered'").fetchone()["c"]
    )
    lake_unclaimed = int(
        conn.execute("SELECT COUNT(*) AS c FROM lake_comments WHERE round_id=0").fetchone()["c"]
    )
    surf_round = kv_get(conn, "surf_round", "0")
    ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
    mismatch, db_engine = check_phonetic_engine_mismatch(conn)

    lines = [
        f"meme-cli AstrBot 插件 v{VERSION}",
        f"  库路径：{db_path}",
        f"  Schema 版本：v{ver}（期望 v{SCHEMA_VERSION}）",
        f"  读音引擎：当前 {PHONETIC_ENGINE}｜库内 {db_engine or '未标记'}",
        f"  词条数：{meme_cnt}｜活跃候选：{cand_active}（过门 ★ {cand_trig}）",
        f"  最新 surf 轮次：#{surf_round}｜待认领群聊消息：{lake_unclaimed}（内存队列 {pending_collect}）",
        f"  冲浪任务：{'运行中' if surf_running else '空闲'}",
    ]
    if mismatch:
        lines.append("  ⚠️ 检测到读音引擎不一致：已自动回退运行时读音计算，可执行 /meme rebuild_phonetic 重建派生缓存。")
    return "\n".join(lines)


def cmd_check(conn: sqlite3.Connection, focus_cid: str = "", page: int = 1) -> str:
    try:
        text, _ = handle_check(conn, focus_cid=focus_cid.strip() or None, page=max(1, int(page)))
        return text
    except MemeError as exc:
        return exc.render()


def cmd_ban(conn: sqlite3.Connection, words: list[str]) -> str:
    try:
        banned = handle_ban(conn, words)
        return f"已精确封禁词头：{', '.join(banned)}"
    except MemeError as exc:
        return exc.render()


def cmd_allow(conn: sqlite3.Connection, words: list[str]) -> str:
    try:
        allowed = handle_allow(conn, words)
        return f"已解除封禁词头：{', '.join(allowed)}"
    except MemeError as exc:
        return exc.render()


def cmd_add(conn: sqlite3.Connection, entry_json: str, force: bool = False) -> str:
    try:
        raw = json.loads(entry_json)
        entry = InductionOutput.from_dict(raw)
        res = add_meme(conn, entry, force=force)
        card_txt, _ = cards.card(res.meme)
        extra = f"\n已收口候选：{', '.join(res.closed_cids)}" if res.closed_cids else ""
        if res.transliteration_suggestions:
            sugs = "、".join(f"{s['head']}({s['score']})" for s in res.transliteration_suggestions)
            extra += f"\n音译候选提示：{sugs}"
        return f"已收录新词条：\n{card_txt}{extra}"
    except MemeError as exc:
        return exc.render()
    except Exception as exc:
        return f"add 参数解析失败：{exc}"


def cmd_iterate(conn: sqlite3.Connection, ref: str, entry_json: str, force: bool = False) -> str:
    try:
        raw = json.loads(entry_json)
        entry = InductionOutput.from_dict(raw)
        res = iterate_meme(conn, ref.strip(), entry, force=force)
        card_txt, _ = cards.card(res.meme)
        return f"已修订词条：\n{card_txt}"
    except MemeError as exc:
        return exc.render()
    except Exception as exc:
        return f"iterate 参数解析失败：{exc}"


def cmd_show(conn: sqlite3.Connection, ref: str, level: str = "card") -> str:
    meme = entry_mod.resolve(conn, ref.strip())
    if meme is None:
        return f"未找到词条：{ref}"
    if level == "brief":
        txt, _ = cards.brief(meme)
        return txt
    if level == "full":
        txt, _ = cards.full(meme, conn)
        return txt
    txt, _ = cards.card(meme)
    return txt


def cmd_rebuild_phonetic(conn: sqlite3.Connection) -> str:
    res = rebuild_phonetic_cache(conn)
    return (
        f"读音派生缓存重建完成：engine={res.engine}，"
        f"更新词条 matcher {res.memes_updated} 条，候选 phonetic_key {res.candidates_updated} 条。"
    )


class SurfTaskManager:
    """Singleton re-entry guard and safe cancellation for background /meme surf tasks."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(
        self,
        conn: sqlite3.Connection,
        db_lock: asyncio.Lock,
        on_done: Callable[[str], Awaitable[None]] | None = None,
        no_fetch: bool = False,
        sessdata: str = "",
        max_videos: int = 12,
        retention_rounds: int = 0,
        phonetic_strength: float | None = None,
    ) -> bool:
        if self.is_running:
            return False

        async def _runner() -> None:
            async with self._lock:
                try:
                    async with db_lock:
                        summary = await run_surf(
                            conn,
                            no_fetch=no_fetch,
                            sessdata=sessdata,
                            max_videos=max_videos,
                            retention_rounds=retention_rounds,
                            phonetic_strength=phonetic_strength,
                        )
                    msg = summary.report
                except asyncio.CancelledError:
                    raise
                except MemeError as exc:
                    msg = exc.render()
                except Exception as exc:
                    msg = f"surf 执行失败：{exc}"
                if on_done is not None:
                    try:
                        await on_done(msg)
                    except Exception:
                        pass

        self._task = asyncio.get_running_loop().create_task(_runner())
        return True

    async def cancel(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
