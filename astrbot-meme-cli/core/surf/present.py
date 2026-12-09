"""Human-readable rendering for surf and check candidate reports."""

from __future__ import annotations

from typing import Sequence

from ..models import Candidate


def format_candidate_line(c: Candidate) -> str:
    star = "★" if c.state == "triggered" else "·"
    burst_txt = f" b={int(c.z_score)}" if c.z_score is not None else ""
    rel_hints: list[str] = []
    for r in c.related[:2]:
        if r.type == "transliteration":
            rel_hints.append(f"音译？→{r.id}({r.score:.2f})")
        elif r.type == "homophone":
            rel_hints.append(f"同音→{r.id}")
        elif r.type == "same_form":
            rel_hints.append(f"同形→{r.id}")
    hint_str = f" [{' / '.join(rel_hints)}]" if rel_hints else ""
    return f"{star} {c.cid} {c.head} ({c.channel}, v={c.distinct_videos}, ev={len(c.evidence_usages)}{burst_txt}){hint_str}"


def format_check_report(
    candidates: Sequence[Candidate],
    focus: Candidate | None = None,
    page: int = 1,
    page_size: int = 15,
) -> str:
    if focus is not None:
        lines = [
            f"候选详情：{format_candidate_line(focus)}",
            f"状态：{focus.state} | 首次：{focus.first_seen} | 最近：{focus.last_seen} | 读音键：{focus.phonetic_key or '-'}",
            "证据用例：",
        ]
        for u in focus.evidence_usages[:10]:
            lines.append(f"  - {u.text}")
        return "\n".join(lines)

    if not candidates:
        return "当前窗口暂无活跃候选。"
    start = max(0, (page - 1) * page_size)
    chunk = candidates[start:start + page_size]
    triggered_cnt = sum(1 for c in candidates if c.state == "triggered")
    lines = [f"候选窗口（共 {len(candidates)} 条，过门 ★ {triggered_cnt} 条，第 {page} 页）："]
    for c in chunk:
        lines.append("  " + format_candidate_line(c))
    return "\n".join(lines)
