"""AstrBot native plugin entry point for meme-cli (astrbot_plugin_meme)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools, register

try:
    from astrbot.api.agents import TextPart  # AstrBot >= 4.30
except ImportError:  # pragma: no cover
    try:
        from astrbot.core.agent.message import TextPart  # AstrBot 4.x < 4.30
    except ImportError:
        TextPart = None  # type: ignore[assignment,misc]

from .adapter.collector import (
    CollectBuffer,
    event_to_ingest_message,
    extract_plain_and_quote,
    is_group_allowed,
    make_group_key,
)
from .adapter.commands import (
    SurfTaskManager,
    cmd_add,
    cmd_allow,
    cmd_ban,
    cmd_check,
    cmd_iterate,
    cmd_rebuild_phonetic,
    cmd_show,
    cmd_status,
)
from .adapter.context import GroupContextBuffer, build_auto_lookup_injection
from .adapter.tools import run_meme_lookup, run_meme_search
from .core.db import connect
from .core.version import VERSION


def _resolve_db_path(config: AstrBotConfig) -> Path:
    configured = str(config.get("db_path") or "").strip()
    if configured:
        return Path(configured).expanduser()
    try:
        data_dir = Path(StarTools.get_data_dir("astrbot_plugin_meme"))
    except Exception:
        data_dir = Path("data") / "plugin_data" / "astrbot_plugin_meme"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "meme.db"


@register(
    "astrbot_plugin_meme",
    "The-Astral-Express-Family",
    "梗百科（meme-cli）纯 Python 原生 AstrBot 插件：群聊收梗、4-Tier 语音接梗与 B 站冲浪策展",
    VERSION,
    "https://github.com/The-Astral-Express-Family/astrbot_plugin_meme",
)
class MemeCliPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = config
        self.db_path = _resolve_db_path(config)
        self.db_lock = asyncio.Lock()
        self.conn = connect(self.db_path)
        self.ctx_buf = GroupContextBuffer(maxlen=10)
        self.collector = CollectBuffer(
            conn=self.conn,
            db_lock=self.db_lock,
            flush_size=int(config.get("flush_size", 200) or 200),
            flush_interval_sec=float(config.get("flush_interval_sec", 30) or 30),
        )
        self.surf_mgr = SurfTaskManager()
        logger.info("[astrbot_plugin_meme] 已加载 v%s，梗库路径：%s", VERSION, self.db_path)

    def _group_allow(self) -> list[str]:
        raw = self.config.get("group_allow")
        return [str(x) for x in raw] if isinstance(raw, list) else []

    def _alpha(self) -> float:
        try:
            return float(self.config.get("phonetic_strength", 0.5))
        except (TypeError, ValueError):
            return 0.5

    # ---- 1. 群聊旁路采集 + 每群 10 条环形上下文缓冲 ----

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE)
    async def on_group_message(self, event: AstrMessageEvent) -> None:
        if not is_group_allowed(event, self._group_allow()):
            return
        group_key = make_group_key(event)
        plain, _ = extract_plain_and_quote(event)
        if group_key and plain:
            self.ctx_buf.push(group_key, plain)
        if self.config.get("enable_collect", True):
            msg = event_to_ingest_message(event)
            if msg is not None:
                self.collector.push(msg)

    # ---- 2. LLM 请求前自动预查梗并注入临时上下文 ----

    @filter.on_llm_request()
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        if not self.config.get("auto_lookup", True):
            return
        group_key = make_group_key(event)
        if group_key is not None and not is_group_allowed(event, self._group_allow()):
            return
        plain, quote = extract_plain_and_quote(event)
        query_text = plain or str(getattr(req, "prompt", "") or "").strip()
        if not query_text:
            return
        ctx_lines = self.ctx_buf.context_for(group_key, query_text, quote_text=quote)
        async with self.db_lock:
            injection = await asyncio.to_thread(
                build_auto_lookup_injection,
                self.conn,
                query_text,
                ctx_lines,
                self._alpha(),
            )
        if not injection:
            return
        if TextPart is not None and hasattr(req, "extra_user_content_parts"):
            part = TextPart(text=injection)
            if hasattr(part, "mark_as_temp"):
                part = part.mark_as_temp()
            req.extra_user_content_parts.append(part)
        else:
            req.system_prompt = (req.system_prompt or "") + f"\n\n{injection}"

    # ---- 3. 群聊极简只读 LLM Tools（不向普通群聊暴露任何写库工具）----

    @filter.llm_tool(name="meme_lookup")
    async def meme_lookup(self, event: AstrMessageEvent, text: str) -> str:
        """识别一段群聊或评论文本里包含的网络梗并返回玩梗卡（含释义、用法与禁忌）。

        Args:
            text(string): 需要识别查梗的原始文本内容
        """
        group_key = make_group_key(event)
        _, quote = extract_plain_and_quote(event)
        ctx_lines = self.ctx_buf.context_for(group_key, text, quote_text=quote)
        async with self.db_lock:
            return await asyncio.to_thread(run_meme_lookup, self.conn, text, ctx_lines, self._alpha())

    @filter.llm_tool(name="meme_search")
    async def meme_search(self, event: AstrMessageEvent, query: str, top: int = 5) -> str:
        """按模糊情境描述、关键词或别名检索梗百科词条。

        Args:
            query(string): 情境描述、关键词或梗名片段
            top(number): 返回条数上限，默认 5
        """
        async with self.db_lock:
            return await asyncio.to_thread(run_meme_search, self.conn, query, int(top), False)

    # ---- 4. 管理员指令组（/meme ...）----

    @filter.command_group("meme")
    def meme(self) -> None:
        """梗百科管理与策展指令组。"""

    @meme.command("status")
    async def meme_status(self, event: AstrMessageEvent) -> Any:
        async with self.db_lock:
            text = await asyncio.to_thread(
                cmd_status,
                self.conn,
                self.db_path,
                self.collector.pending_count,
                self.surf_mgr.is_running,
            )
        yield event.plain_result(text)

    @meme.command("show")
    async def meme_show(self, event: AstrMessageEvent, ref: str, level: str = "card") -> Any:
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_show, self.conn, ref, level)
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("check")
    async def meme_check(self, event: AstrMessageEvent, focus: str = "", page: int = 1) -> Any:
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_check, self.conn, focus, page)
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("surf")
    async def meme_surf(self, event: AstrMessageEvent, mode: str = "") -> Any:
        if self.surf_mgr.is_running:
            yield event.plain_result("已有 surf 任务正在后台运行，请等待本轮完成后再试。")
            return
        await self.collector.flush()
        no_fetch = mode.strip().lower() in ("no-fetch", "nofetch", "local")
        origin = event.unified_msg_origin

        async def _notify(report: str) -> None:
            try:
                await self.context.send_message(origin, MessageChain().message(report))
            except Exception as exc:
                logger.warning("[astrbot_plugin_meme] 推送 surf 结果失败：%s", exc)

        started = self.surf_mgr.start(
            conn=self.conn,
            db_lock=self.db_lock,
            on_done=_notify,
            no_fetch=no_fetch,
            sessdata=str(self.config.get("bili_sessdata") or ""),
            max_videos=int(self.config.get("surf_max_videos", 12) or 12),
            retention_rounds=int(self.config.get("lake_retention_rounds", 0) or 0),
            phonetic_strength=self._alpha(),
        )
        if started:
            tip = "（仅本地群聊池模式）" if no_fetch else "（B 站热门 + 群聊池）"
            yield event.plain_result(f"已启动后台 surf 任务{tip}，完成后将推送报告。")
        else:
            yield event.plain_result("已有 surf 任务正在后台运行。")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("ban")
    async def meme_ban(self, event: AstrMessageEvent, head: str) -> Any:
        words = [w for w in head.split() if w.strip()]
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_ban, self.conn, words)
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("allow")
    async def meme_allow(self, event: AstrMessageEvent, head: str) -> Any:
        words = [w for w in head.split() if w.strip()]
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_allow, self.conn, words)
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("add")
    async def meme_add(self, event: AstrMessageEvent, entry_json: str) -> Any:
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_add, self.conn, entry_json, False)
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("iterate")
    async def meme_iterate(self, event: AstrMessageEvent, ref: str, entry_json: str) -> Any:
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_iterate, self.conn, ref, entry_json, False)
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @meme.command("rebuild_phonetic")
    async def meme_rebuild_phonetic(self, event: AstrMessageEvent) -> Any:
        async with self.db_lock:
            text = await asyncio.to_thread(cmd_rebuild_phonetic, self.conn)
        yield event.plain_result(text)

    # ---- 5. 生命周期收尾：安全取消后台任务、强制刷盘并关闭连接 ----

    async def terminate(self) -> None:
        await self.surf_mgr.cancel()
        await self.collector.dispose()
        try:
            self.conn.close()
        except Exception:
            pass
        logger.info("[astrbot_plugin_meme] 插件已安全卸载并完成刷盘。")
