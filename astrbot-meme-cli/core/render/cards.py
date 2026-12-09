"""Three-level card renderer matching TS src/render/cards.ts."""

from __future__ import annotations

import sqlite3
from typing import Any

from .. import audit
from ..models import Meme

KIND_CN: dict[str, str] = {
    "word": "词梗",
    "formula": "公式梗",
    "format": "格式梗",
    "interaction": "交互梗",
    "event": "事件梗",
    "derived": "衍生梗",
}


def _kind_cn(k: str) -> str:
    return KIND_CN.get(k, k)


def brief(m: Meme) -> tuple[str, dict[str, Any]]:
    aggression = m.card.aggression or "-"
    d = {
        "id": m.id,
        "name": m.name,
        "class": m.meme_class,
        "class_cn": _kind_cn(m.meme_class),
        "gist": m.card.gist,
        "aggression": aggression,
        "state": m.state,
    }
    text = f"{m.id} {m.name} | {d['class_cn']} | {m.card.gist} | 攻击性{aggression} | {m.state}"
    return text, d


def _minimal(m: Meme) -> tuple[str, dict[str, Any]]:
    hint = "记得但记不全：确认活跃后自动恢复完整卡（再次命中或 edit revive）"
    d = {
        "id": m.id,
        "name": m.name,
        "gist": m.card.gist,
        "state": m.state,
        "minimal": True,
        "hint": hint,
    }
    label = "已归档" if m.state == "tombstone" else m.state
    text = f"{m.id} {m.name} | {label} | {m.card.gist}\n  {hint}"
    return text, d


def card(m: Meme) -> tuple[str, dict[str, Any]]:
    if m.state == "tombstone" or m.revived_pending:
        return _minimal(m)
    lines = [f"{m.id} {m.name}（{_kind_cn(m.meme_class)}）"]
    if m.aliases:
        lines.append(f"  又名：{'、'.join(m.aliases[:5])}")
    lines.append(f"  {m.card.gist}")
    usage = m.card.usage[:3] if m.state != "fading" else m.card.usage[:1]
    for u in usage:
        lines.append(f"  · {u}")
    extras: list[str] = []
    if m.card.taboo:
        extras.append(f"忌:{m.card.taboo}")
    if m.card.register:
        extras.append(f"域:{m.card.register}")
    if m.card.aggression:
        extras.append(f"攻击性:{m.card.aggression}")
    if extras:
        lines.append("  " + " | ".join(extras))
    if m.state == "observing":
        lines.append("  [observing] 观察期词条：可安全用于理解，表达使用前先 full 核对")
    if m.state == "fading":
        lines.append("  [fading] 衰减中：例句已压缩，完整内容 full")
    d = {
        "id": m.id,
        "name": m.name,
        "class": m.meme_class,
        "state": m.state,
        "aliases": list(m.aliases),
        "gist": m.card.gist,
        "usage": usage,
        "taboo": m.card.taboo,
        "register": m.card.register,
        "aggression": m.card.aggression,
    }
    return "\n".join(lines), d


def full(m: Meme, conn: sqlite3.Connection | None = None) -> tuple[str, dict[str, Any]]:
    text, d0 = card(m)
    d = dict(d0)
    lines = [text, ""]
    parent_txt = f"｜父梗 {m.lineage.parent}（{m.lineage.mutation}）" if m.lineage.parent else ""
    lines.append(f"  词源：约 {m.birth.circa or '未知'}{parent_txt}")
    matcher_desc = f"已编译（{len(m.matcher.patterns)} 模式）" if m.matcher else "纯向量"
    lines.append(f"  匹配器：{matcher_desc}")
    if m.examples:
        lines.append("  例句：")
        exs = m.examples if m.state != "fading" else m.examples[1:]
        for e in exs:
            lines.append(f"    - {e}")
    if m.drift:
        lines.append("  词义演化：")
        for dr in m.drift:
            ev = f"（证据 {dr.evidence}）" if dr.evidence else ""
            lines.append(f"    - {dr.period}: {dr.change}{ev}")
    lines.append(
        f"  统计：近30天日均 {m.stats.wild_freq_30d:.2f}｜峰值 {m.stats.peak_freq:.2f}"
        f"｜最近出现 {m.stats.last_seen or '未观测'}"
    )
    d["birth_circa"] = m.birth.circa
    d["lineage"] = m.lineage.to_dict()
    d["matcher"] = "compiled" if m.matcher else None
    d["examples"] = list(m.examples)
    d["drift"] = [dr.to_dict() for dr in m.drift]
    d["stats"] = m.stats.to_dict()
    if conn is not None:
        logs = audit.for_meme(conn, m.id)
        d["audit"] = [a.to_dict() for a in logs]
        lines.append("  审计：" + ("" if logs else "（无记录）"))
        for a in logs[-10:]:
            lines.append(f"    - {a.ts[:19]} {a.action}({a.source})")
    return "\n".join(lines), d
