"""Cross-language SQLite compatibility smoke helper for ci-compat.yml.

Usage:
  python3 tests/compat_smoke.py seed <db_path>
  python3 tests/compat_smoke.py verify <db_path>
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.db import connect  # noqa: E402
from core.induct.inductor import add_meme  # noqa: E402
from core.match.pipeline import lookup  # noqa: E402
from core.models import InductionOutput  # noqa: E402


def seed(db_path: str) -> None:
    conn = connect(db_path)
    try:
        entries = [
            {
                "name": "豪猫",
                "aliases": [],
                "class": "word",
                "card": {"gist": "好猫的谐音称呼", "usage": ["这只豪猫真乖"]},
                "examples": ["这只豪猫真乖"],
                "matcher": {"patterns": [{"kind": "lex", "terms": ["豪猫"]}]},
            },
            {
                "name": "一眼X鉴定为Y",
                "aliases": [],
                "class": "formula",
                "card": {"gist": "一眼定性模板梗", "usage": ["一眼丁真鉴定为纯真"]},
                "examples": ["一眼丁真鉴定为纯真"],
                "matcher": {"patterns": [{"kind": "skeleton", "tokens": ["一眼", "<ent>", "鉴定为", "<ent>"]}]},
            },
            {
                "name": "急了急了",
                "aliases": [],
                "class": "interaction",
                "card": {"gist": "接话调侃破防", "usage": ["上句：我没有破防 本句：他急了他急了"]},
                "examples": ["上句：我没有破防 本句：他急了他急了"],
                "matcher": {
                    "patterns": [
                        {
                            "kind": "interaction",
                            "trigger": {"lex": ["没有破防"]},
                            "response": {"lex": ["他急了"]},
                        }
                    ]
                },
            },
        ]
        for raw in entries:
            add_meme(conn, InductionOutput.from_dict(raw), force=True)
    finally:
        conn.close()


def verify(db_path: str) -> None:
    conn = connect(db_path)
    try:
        h_lit = lookup(conn, "这只豪猫真乖")
        assert any(h.name == "豪猫" and h.tier == 1 for h in h_lit), f"literal miss: {h_lit}"

        h_ph = lookup(conn, "这只蚝猫真乖")
        assert any(h.name == "豪猫" and h.tier == 2 for h in h_ph), f"phonetic miss: {h_ph}"

        h_sk = lookup(conn, "一眼丁真鉴定为纯真")
        assert any(h.name == "一眼X鉴定为Y" and h.tier == 1 for h in h_sk), f"skeleton miss: {h_sk}"

        h_int = lookup(conn, "他急了他急了", ctx_lines=["我没有破防", "他急了他急了"])
        assert any(h.name == "急了急了" and h.tier == 3 for h in h_int), f"interaction miss: {h_int}"
        print(f"Python verify OK on {db_path}")
    finally:
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("seed", "verify"):
        sys.exit("Usage: compat_smoke.py <seed|verify> <db_path>")
    if sys.argv[1] == "seed":
        seed(sys.argv[2])
    else:
        verify(sys.argv[2])
