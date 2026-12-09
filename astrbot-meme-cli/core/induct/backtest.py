"""Matcher holdout recall and negative-sample precision backtest."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from typing import Sequence

from ..lake import random_negative_comments
from ..match.pipeline import CompiledMatcher, PhoneticOptions, match_compiled
from ..models import Meme

_RE_INTERACTION_SPLIT = re.compile(r"上句[：:]\s*(.+?)\s*本句[：:]\s*(.+)")


@dataclass(slots=True)
class BacktestResult:
    passed: bool
    recall: float
    precision: float
    missed_positives: list[str] = field(default_factory=list)
    false_positives: list[str] = field(default_factory=list)


def _split_sample(sample: str) -> tuple[str, list[str] | None]:
    m = _RE_INTERACTION_SPLIT.search(sample)
    if m:
        prev, cur = m.group(1).strip(), m.group(2).strip()
        return cur, [prev, cur]
    return sample, None


def run_backtest(
    conn: sqlite3.Connection,
    meme: Meme,
    holdout_texts: Sequence[str],
    neg_count: int = 80,
    min_recall: float = 0.6,
    min_precision: float = 0.9,
) -> BacktestResult:
    if meme.matcher is None:
        return BacktestResult(passed=True, recall=1.0, precision=1.0)
    cm = CompiledMatcher(meme, PhoneticOptions())
    pos_hits = 0
    missed: list[str] = []
    for sample in holdout_texts:
        text, ctx = _split_sample(sample)
        if match_compiled(cm, text, ctx) is not None:
            pos_hits += 1
        else:
            missed.append(sample)
    recall = pos_hits / len(holdout_texts) if holdout_texts else 1.0

    exclude_like = [meme.name, *meme.aliases, *cm.all_lex_terms()]
    negs = random_negative_comments(conn, neg_count, exclude_like)
    fp_samples: list[str] = []
    for neg in negs:
        if match_compiled(cm, neg, None) is not None:
            fp_samples.append(neg[:100])
    tp_proxy = max(pos_hits, 1)
    precision = tp_proxy / (tp_proxy + len(fp_samples)) if (tp_proxy + len(fp_samples)) else 1.0
    passed = recall >= min_recall and precision >= min_precision
    return BacktestResult(
        passed=passed,
        recall=round(recall, 4),
        precision=round(precision, 4),
        missed_positives=missed[:5],
        false_positives=fp_samples[:5],
    )
