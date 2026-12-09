"""Self-contained unit tests for Tier 2 phonetic matching and E2C transliteration."""

from __future__ import annotations

import pytest

from core.match.pipeline import CompiledMatcher, PhoneticOptions, match_compiled
from core.models import Card, Meme, parse_matcher_spec
from core.phonetic.translit import TRANSLIT_MIN_SCORE, transliteration_score

# Migrated from the former benchmarks/phonetic-v1 (23 regression cases)
PHONETIC_LEX_CASES: list[tuple[str, str, str, bool, int | None]] = [
    ("ph-0001", "豪猫", "蚝猫", True, 2),
    ("ph-0002", "豪猫", "好猫", True, 2),
    ("ph-0003", "豪猫", "蚝貓", True, 2),
    ("ph-0004", "太典了", "太癫了", True, 2),
    ("ph-0005", "好像串了", "好像穿了", True, 2),
    ("ph-0006", "伟大无需多言", "味大无需多盐", True, 2),
    ("ph-0007", "伟大无需多言", "尾达无须多盐", True, 2),
    ("ph-0008", "伟大无需多言", "味大无须多羊", True, 2),
    ("ph-0009", "伟大无需多言", "伟大无需dy", True, 2),
    ("ph-0010", "Claude大小姐", "Claude大笑姐", True, 2),
    ("ph-0012", "豪猫", "蚝猫真可爱", True, 2),
    ("ph-0013", "好像串了", "好像创了", True, 2),
    ("hn-0008", "豪猫", "豪猫", True, 1),
    ("hn-0001", "豪猫", "蚝锚", False, None),
    ("hn-0002", "豪猫", "号毛", False, None),
    ("hn-0003", "俺也一样", "我也一样", False, None),
    ("hn-0004", "伟大无需多言", "伟大wxdy", False, None),
    ("hn-0005", "伟大无需多言", "伟大无需多吃", False, None),
    ("hn-0006", "豪猫", "耗毛", False, None),
    ("hn-0007", "好像串了", "好像串门了", False, None),
    ("hn-0009", "克拉德大小姐", "claude大小姐", False, None),
    ("hn-0010", "好栓", "好酸", False, None),
]


@pytest.mark.parametrize("case_id,term,text,expect_hit,expect_tier", PHONETIC_LEX_CASES)
def test_phonetic_lex_regression(
    case_id: str,
    term: str,
    text: str,
    expect_hit: bool,
    expect_tier: int | None,
) -> None:
    spec = parse_matcher_spec({"patterns": [{"kind": "lex", "terms": [term]}], "constraints": {}})
    meme = Meme(id=f"m_{case_id}", name=term, card=Card(gist="unit"), matcher=spec)
    hit = match_compiled(CompiledMatcher(meme, PhoneticOptions()), text, None)
    if expect_hit:
        assert hit is not None, f"{case_id}: expected hit for {term!r} <- {text!r}"
        if expect_tier is not None:
            assert hit.tier == expect_tier
    else:
        assert hit is None, f"{case_id}: expected miss for {term!r} <- {text!r}, got {hit}"


def test_phonetic_skeleton_regression() -> None:
    # ph-0011: skeleton fixed segment phonetic match
    spec = parse_matcher_spec(
        {"patterns": [{"kind": "skeleton", "tokens": ["已严肃", "<ent>"]}], "constraints": {}}
    )
    meme = Meme(id="m_ph0011", name="已严肃<ent>", card=Card(gist="unit"), matcher=spec)
    hit = match_compiled(CompiledMatcher(meme, PhoneticOptions()), "已严素鉴赏", None)
    assert hit is not None
    assert hit.tier == 2


# Migrated from the former benchmarks/transliteration-v1 (26 regression cases)
TRANSLIT_CASES: list[tuple[str, str, str, bool]] = [
    ("tl-0001", "Claude", "克劳德", True),
    ("tl-0002", "heavy god", "还未尬到", True),
    ("tl-0003", "iPhone", "爱疯", True),
    ("tl-0004", "Niko", "尼科", True),
    ("tl-0005", "Grok", "格洛克", True),
    ("tl-0009", "Mujica", "母鸡卡", True),
    ("tl-0010", "Claude大小姐", "克劳德大小姐", True),
    ("tn-0001", "music", "大学习", False),
    ("tn-0002", "falcons", "已严肃", False),
    ("tn-0003", "deepseek", "大学习", False),
    ("tn-0004", "Claude", "已严肃", False),
    ("tn-0005", "iPhone", "大学习", False),
    ("tn-0006", "niko", "大学习", False),
    ("tn-0007", "pizza", "还未尬到", False),
    ("tn-0008", "true", "最的一集", False),
    ("tn-0009", "grok", "已严肃", False),
    ("tn-0010", "falcons", "母鸡卡", False),
    ("tn-0011", "play", "魔了", False),
    ("tn-0012", "follow", "魔了", False),
    ("tn-0013", "hhh", "齁齁齁", False),
    ("tn-0014", "UI", "鱼来", False),
    ("tn-0015", "is", "笑死", False),
    ("tn-0016", "Follow", "爆了", False),
    ("tn-0017", "Pro", "魔了", False),
    ("tn-0018", "Pro大小姐", "魔了大小姐", False),
    ("tn-0019", "Claude大小姐", "克劳德已严肃", False),
]


@pytest.mark.parametrize("case_id,en,zh,expect_hit", TRANSLIT_CASES)
def test_transliteration_regression(
    case_id: str,
    en: str,
    zh: str,
    expect_hit: bool,
) -> None:
    score = transliteration_score(en, zh)
    if expect_hit:
        assert score is not None and score >= TRANSLIT_MIN_SCORE, (
            f"{case_id}: expected hit for {en!r} <-> {zh!r}, got {score}"
        )
    else:
        assert score is None or score < TRANSLIT_MIN_SCORE, (
            f"{case_id}: expected miss for {en!r} <-> {zh!r}, got {score}"
        )
