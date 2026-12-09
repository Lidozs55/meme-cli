"""Tests for AstrBot adapter (collector, context ring buffer, tools, commands, and surf loop)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from adapter.collector import (
    CollectBuffer,
    event_to_ingest_message,
    extract_plain_and_quote,
    is_group_allowed,
    make_group_key,
)
from adapter.commands import (
    SurfTaskManager,
    cmd_add,
    cmd_allow,
    cmd_ban,
    cmd_check,
    cmd_status,
)
from adapter.context import GroupContextBuffer, build_auto_lookup_injection
from adapter.tools import run_meme_lookup, run_meme_search
from core.db import connect
from core.induct.inductor import add_meme
from core.models import InductionOutput


@dataclass
class Plain:
    text: str


@dataclass
class Image:
    url: str


@dataclass
class Reply:
    message_str: str


@dataclass
class _FakeSender:
    user_id: str = "u_1001"


@dataclass
class _FakeMsgObj:
    message: list[Any]
    message_id: str = "msg_1"
    group_id: str = "987654321"
    timestamp: int = 1733700000
    sender: _FakeSender = field(default_factory=_FakeSender)
    message_str: str = ""


class _FakeEvent:
    def __init__(
        self,
        segments: list[Any],
        platform: str = "aiocqhttp",
        group_id: str = "987654321",
        msg_id: str = "msg_1",
        sender_id: str = "u_1001",
    ) -> None:
        self._platform = platform
        self._group_id = group_id
        self._sender_id = sender_id
        self.unified_msg_origin = f"default:GroupMessage:{sender_id}_{group_id}"  # unique_session format
        self.message_obj = _FakeMsgObj(
            message=segments,
            message_id=msg_id,
            group_id=group_id,
            sender=_FakeSender(sender_id),
        )

    def get_platform_name(self) -> str:
        return self._platform

    def get_group_id(self) -> str:
        return self._group_id

    def get_sender_id(self) -> str:
        return self._sender_id

    def get_sender_name(self) -> str:
        return "Tester"


def test_native_segment_extraction_and_group_isolation() -> None:
    ev_qq = _FakeEvent([Reply("上句没有破防"), Plain("他急了"), Image("http://x/a.png"), Plain("他急了")], platform="aiocqhttp", group_id="10086")
    ev_dc = _FakeEvent([Plain("hello")], platform="discord", group_id="10086")

    plain, quote = extract_plain_and_quote(ev_qq)
    assert plain == "他急了他急了"
    assert quote == "上句没有破防"

    # Must use get_group_id() + platform, ignoring unique_session unified_msg_origin
    assert make_group_key(ev_qq) == "aiocqhttp:10086"
    assert make_group_key(ev_dc) == "discord:10086"
    assert make_group_key(ev_qq) != make_group_key(ev_dc)

    assert is_group_allowed(ev_qq, []) is True
    assert is_group_allowed(ev_qq, ["10086"]) is True
    assert is_group_allowed(ev_qq, ["aiocqhttp:10086"]) is True
    assert is_group_allowed(ev_dc, ["aiocqhttp:10086"]) is False


def test_collector_surf_curation_and_auto_lookup_closed_loop(tmp_path: Path) -> None:
    async def _run() -> None:
        db_file = tmp_path / "e2e.db"
        conn = connect(db_file)
        db_lock = asyncio.Lock()
        try:
            buf = CollectBuffer(conn, db_lock, flush_size=10, flush_interval_sec=60.0)
            # Simulate recurring group chat slang across 2 groups
            for g in ("g1", "g2"):
                for i in range(3):
                    ev = _FakeEvent(
                        [Plain("今天真是太抽象派了哈哈")],
                        platform="aiocqhttp",
                        group_id=g,
                        msg_id=f"{g}_{i}",
                        sender_id=f"u_{i}",
                    )
                    msg = event_to_ingest_message(ev)
                    assert msg is not None
                    buf.push(msg)

            assert buf.pending_count == 6
            await buf.dispose()
            assert buf.pending_count == 0

            # Run local surf (no_fetch=True) via SurfTaskManager
            mgr = SurfTaskManager()
            done_event = asyncio.Event()
            reports: list[str] = []

            async def _on_done(report: str) -> None:
                reports.append(report)
                done_event.set()

            assert mgr.start(conn, db_lock, on_done=_on_done, no_fetch=True) is True
            await asyncio.wait_for(done_event.wait(), timeout=5.0)
            assert reports and "surf #1 完成" in reports[0]
            assert "认领群聊 6 条" in reports[0]

            # Check status & candidate window
            status_txt = cmd_status(conn, db_file)
            assert "Schema 版本：v3" in status_txt
            check_txt = cmd_check(conn)
            assert "候选窗口" in check_txt

            # Ban and allow roundtrip
            assert "已精确封禁" in cmd_ban(conn, ["太抽象派了"])
            assert "已解除封禁" in cmd_allow(conn, ["太抽象派了"])

            # Add meme via admin command
            add_out = cmd_add(
                conn,
                '{"name":"抽象派","class":"word","card":{"gist":"形容离谱到像艺术流派的行为","usage":["这操作太抽象派了"]},"examples":["这操作太抽象派了"],"matcher":{"patterns":[{"kind":"lex","terms":["抽象派"]}]}}',
            )
            assert "已收录新词条" in add_out

            # Context ring buffer + auto lookup injection + read-only tools
            ctx_buf = GroupContextBuffer(maxlen=10)
            ctx_buf.push("aiocqhttp:g1", "刚才发生了什么")
            ctx_lines = ctx_buf.context_for("aiocqhttp:g1", "这操作太抽象派了")
            inj = build_auto_lookup_injection(conn, "这操作太抽象派了", ctx_lines)
            assert inj is not None and "抽象派" in inj

            assert "抽象派" in run_meme_lookup(conn, "这操作太抽象派了", ctx_lines)
            assert "抽象派" in run_meme_search(conn, "艺术流派")
        finally:
            conn.close()

    asyncio.run(_run())
