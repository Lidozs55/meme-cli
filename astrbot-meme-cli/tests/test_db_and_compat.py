"""Unit tests for SQLite schema contract, phonetic_engine guard, induction, and FTS5 retrieval."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from core import entries as entry_mod
from core.db import connect, kv_get, kv_set
from core.errors import MemeError
from core.induct.inductor import add_meme, iterate_meme
from core.lake import qq_synthetic_id
from core.maintenance import rebuild_phonetic_cache
from core.match.pipeline import check_phonetic_engine_mismatch, lookup
from core.models import InductionOutput
from core.retrieve.fuse import hybrid_search
from core.version import APP_ID, PHONETIC_ENGINE, SCHEMA_VERSION


def test_fresh_db_guards_and_phonetic_engine(tmp_path: Path) -> None:
    db_file = tmp_path / "meme.db"
    conn = connect(db_file)
    try:
        assert int(conn.execute("PRAGMA application_id").fetchone()[0]) == APP_ID
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION
        assert kv_get(conn, "phonetic_engine") == PHONETIC_ENGINE
    finally:
        conn.close()

    # Foreign SQLite file must be rejected
    bad = tmp_path / "foreign.db"
    c2 = sqlite3.connect(bad)
    c2.execute("CREATE TABLE t(x INT)")
    c2.commit()
    c2.close()
    with pytest.raises(MemeError) as ei:
        connect(bad)
    assert ei.value.code == "MEME_DB_FOREIGN"


def test_cross_engine_mismatch_fallback_and_rebuild(tmp_path: Path) -> None:
    db_file = tmp_path / "cross.db"
    conn = connect(db_file)
    try:
        entry = InductionOutput.from_dict(
            {
                "name": "豪猫",
                "aliases": [],
                "class": "word",
                "card": {"gist": "对好猫的谐音称呼", "usage": ["这只豪猫真可爱"], "aggression": "低"},
                "examples": ["这只豪猫真可爱"],
                "matcher": {
                    "patterns": [{"kind": "lex", "terms": ["豪猫"]}],
                    "constraints": {},
                    # Intentionally poison compiled_readings to simulate another engine's mismatch
                    "compiled_readings": {"豪猫": ["bad1", "bad2"]},
                },
            }
        )
        res = add_meme(conn, entry, force=True)
        # Overwrite compiled_readings in DB and set engine to ts:pinyin-pro
        m = entry_mod.get(conn, res.meme.id)
        assert m is not None and m.matcher is not None
        m.matcher.compiled_readings = {"豪猫": ["zzz1", "zzz2"]}
        entry_mod.save(conn, m)
        kv_set(conn, "phonetic_engine", "ts:pinyin-pro")

        mismatch, engine = check_phonetic_engine_mismatch(conn)
        assert mismatch is True
        assert engine == "ts:pinyin-pro"

        # Lookup MUST ignore poisoned TS compiled_readings and fall back to pypinyin runtime!
        hits = lookup(conn, "这只蚝猫真可爱")
        assert len(hits) == 1
        assert hits[0].meme_id == res.meme.id
        assert hits[0].tier == 2

        # Rebuild cache updates compiled_readings and kv_meta.phonetic_engine
        rb = rebuild_phonetic_cache(conn)
        assert rb.engine == PHONETIC_ENGINE
        assert rb.memes_updated == 1
        assert kv_get(conn, "phonetic_engine") == PHONETIC_ENGINE
        m2 = entry_mod.get(conn, res.meme.id)
        assert m2 is not None and m2.matcher is not None
        assert m2.matcher.compiled_readings == {"豪猫": ["hao2", "mao1"]}
    finally:
        conn.close()


def test_add_iterate_lookup_all_tiers_and_search(tmp_path: Path) -> None:
    conn = connect(tmp_path / "all.db")
    try:
        # 1. Word + phonetic
        add_meme(
            conn,
            InductionOutput.from_dict(
                {
                    "name": "我软脚了",
                    "aliases": ["软脚了"],
                    "class": "word",
                    "card": {"gist": "关键局操作变形自嘲", "usage": ["决胜局我软脚了"], "aggression": "低"},
                    "examples": ["决胜局我软脚了"],
                    "matcher": {
                        "patterns": [{"kind": "lex", "terms": ["我软脚了", "软脚了"]}],
                        "constraints": {"forbid_inner": True},
                    },
                }
            ),
        )
        # 2. Skeleton formula
        add_meme(
            conn,
            InductionOutput.from_dict(
                {
                    "name": "一眼X鉴定为Y",
                    "class": "formula",
                    "card": {"gist": "调侃式一眼定性公式", "usage": ["一眼丁真鉴定为纯真"]},
                    "examples": ["一眼丁真鉴定为纯真"],
                    "matcher": {
                        "patterns": [{"kind": "skeleton", "tokens": ["一眼", "<ent>", "鉴定为", "<ent>"]}],
                    },
                }
            ),
        )
        # 3. Interaction meme
        add_meme(
            conn,
            InductionOutput.from_dict(
                {
                    "name": "急了急了",
                    "class": "interaction",
                    "card": {"gist": "接话调侃对方破防", "usage": ["上句：我没有破防 本句：他急了他急了"]},
                    "examples": ["上句：我没有破防 本句：他急了他急了"],
                    "matcher": {
                        "patterns": [
                            {
                                "kind": "interaction",
                                "trigger": {"lex": ["没有破防", "没急"]},
                                "response": {"lex": ["他急了", "急了急了"]},
                            }
                        ]
                    },
                }
            ),
        )

        # Verify Tier 1 lex
        h1 = lookup(conn, "这把决胜局我软脚了")
        assert h1 and h1[0].tier == 1 and h1[0].name == "我软脚了"

        # Verify Tier 1 skeleton
        h2 = lookup(conn, "一眼丁真鉴定为纯真")
        assert h2 and h2[0].tier == 1 and h2[0].method == "skeleton"

        # Verify Tier 3 interaction (only fires with ctx_lines)
        assert not lookup(conn, "他急了他急了", ctx_lines=None)
        h3 = lookup(conn, "他急了他急了", ctx_lines=["我没有破防啊", "他急了他急了"])
        assert h3 and h3[0].tier == 3 and h3[0].method == "interaction"

        # Verify FTS5 search
        sres = hybrid_search(conn, "关键局操作变形")
        assert sres and sres[0].meme.name == "我软脚了"

        # Verify iterate records drift
        it = iterate_meme(
            conn,
            "我软脚了",
            InductionOutput.from_dict(
                {
                    "name": "我软脚了",
                    "aliases": ["软脚了", "脚软了"],
                    "class": "word",
                    "card": {"gist": "关键时刻操作拉胯的自嘲", "usage": ["决胜局我软脚了"]},
                    "examples": ["决胜局我软脚了"],
                    "matcher": {"patterns": [{"kind": "lex", "terms": ["我软脚了", "软脚了"]}]},
                }
            ),
        )
        assert len(it.meme.drift) == 1
    finally:
        conn.close()


def test_qq_synthetic_id_deterministic_negative() -> None:
    a = qq_synthetic_id("aiocqhttp:123456")
    b = qq_synthetic_id("discord:123456")
    assert a < 0 and b < 0 and a != b
    assert a == qq_synthetic_id("aiocqhttp:123456")
