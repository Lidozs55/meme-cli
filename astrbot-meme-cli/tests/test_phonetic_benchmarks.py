"""Regression gates against shared golden benchmarks (phonetic-v1 & transliteration-v1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.match.pipeline import CompiledMatcher, PhoneticOptions, match_compiled
from core.models import Card, Meme, parse_matcher_spec
from core.phonetic.translit import TRANSLIT_MIN_SCORE, transliteration_score

BENCH_DIR = Path(__file__).resolve().parent.parent.parent / "benchmarks"


@pytest.mark.skipif(
    not (BENCH_DIR / "phonetic-v1" / "cases.jsonl").exists(),
    reason="shared benchmarks/ directory not present",
)
def test_phonetic_v1_benchmark() -> None:
    tp = fp = fn = tn = 0
    for line in (BENCH_DIR / "phonetic-v1" / "cases.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if "skeleton" in row:
            pats = [{"kind": "skeleton", "tokens": row["skeleton"]}]
            label = " ".join(row["skeleton"])
        elif "tokens" in row:
            pats = [{"kind": "skeleton", "tokens": row["tokens"]}]
            label = " ".join(row["tokens"])
        else:
            pats = [{"kind": "lex", "terms": [row["term"]]}]
            label = row["term"]
        spec_dict = {"patterns": pats, "constraints": row.get("constraints", {})}
        if row.get("phonetic"):
            spec_dict["phonetic"] = row["phonetic"]
        if row.get("exclude_surface"):
            spec_dict["exclude_surface"] = row["exclude_surface"]
        if row.get("phonetic_strength") is not None:
            spec_dict["phonetic_strength"] = row["phonetic_strength"]
        meme = Meme(id="m_bench", name=label, card=Card(gist="bench"), matcher=parse_matcher_spec(spec_dict))
        cm = CompiledMatcher(meme, PhoneticOptions(cli=row.get("alpha")))
        hit = match_compiled(cm, row["text"], None)
        pred = hit is not None
        want = row["expect"] == "hit"
        if pred and want:
            tp += 1
        elif pred and not want:
            fp += 1
        elif not pred and want:
            fn += 1
        else:
            tn += 1

    prec = tp / (tp + fp) if (tp + fp) else 1.0
    rec = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    assert f1 >= 0.90, f"phonetic-v1 F1={f1:.3f} (TP={tp} FP={fp} FN={fn} TN={tn})"


@pytest.mark.skipif(
    not (BENCH_DIR / "transliteration-v1" / "cases.jsonl").exists(),
    reason="shared benchmarks/ directory not present",
)
def test_transliteration_v1_benchmark() -> None:
    tp = fp = fn = tn = 0
    for line in (BENCH_DIR / "transliteration-v1" / "cases.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        score = transliteration_score(row["en"], row["zh"])
        pred = score is not None and score >= TRANSLIT_MIN_SCORE
        want = row["expect"] == "hit"
        if pred and want:
            tp += 1
        elif pred and not want:
            fp += 1
        elif not pred and want:
            fn += 1
        else:
            tn += 1

    prec = tp / (tp + fp) if (tp + fp) else 1.0
    rec = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    assert f1 >= 0.90, f"transliteration-v1 F1={f1:.3f} (TP={tp} FP={fp} FN={fn} TN={tn})"
