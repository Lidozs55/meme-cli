"""Domain models and strict schema parsing matching spec/entry.schema.json."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

KINDS = ("word", "formula", "format", "interaction", "event", "derived")
MEME_STATES = ("observing", "active", "fading", "tombstone")
CAND_STATES = ("pending", "triggered", "inducted", "rejected")
CHANNELS = ("phrase", "skeleton", "image", "copy")
RELATED_TYPES = ("same_form", "derived", "related", "homophone", "transliteration")


def now_iso(dt: datetime | None = None) -> str:
    """Local ISO timestamp (YYYY-MM-DDTHH:MM:SS), lexically comparable with TS nowIso()."""
    d = dt or datetime.now()
    return d.strftime("%Y-%m-%dT%H:%M:%S")


def today_iso(dt: datetime | None = None) -> str:
    return now_iso(dt)[:10]


@dataclass(slots=True)
class Card:
    gist: str
    usage: list[str] = field(default_factory=list)
    taboo: str | None = None
    register: str | None = None
    aggression: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "gist": self.gist,
            "usage": list(self.usage),
            "taboo": self.taboo,
            "register": self.register,
            "aggression": self.aggression,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Card:
        if not isinstance(raw, dict) or not isinstance(raw.get("gist"), str):
            raise ValueError("card.gist must be a string")
        return cls(
            gist=raw["gist"],
            usage=[str(x) for x in (raw.get("usage") or [])],
            taboo=raw.get("taboo") if raw.get("taboo") is not None else None,
            register=raw.get("register") if raw.get("register") is not None else None,
            aggression=raw.get("aggression") if raw.get("aggression") is not None else None,
        )


@dataclass(slots=True)
class UsageSample:
    text: str
    aid: int = 0
    rpid: int = 0
    root: int = 0
    parent: int = 0
    mid: int = 0
    ctime: int = 0
    chain: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "aid": self.aid,
            "rpid": self.rpid,
            "root": self.root,
            "parent": self.parent,
            "mid": self.mid,
            "ctime": self.ctime,
            "chain": self.chain,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> UsageSample:
        return cls(
            text=str(raw.get("text", "")),
            aid=int(raw.get("aid", 0)),
            rpid=int(raw.get("rpid", 0)),
            root=int(raw.get("root", 0)),
            parent=int(raw.get("parent", 0)),
            mid=int(raw.get("mid", 0)),
            ctime=int(raw.get("ctime", 0)),
            chain=bool(raw.get("chain", False)),
        )


@dataclass(slots=True)
class RelatedRef:
    id: str
    type: str
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type, "score": self.score}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RelatedRef:
        t = str(raw.get("type", "related"))
        if t not in RELATED_TYPES:
            t = "related"
        return cls(id=str(raw["id"]), type=t, score=float(raw.get("score", 0.0)))


@dataclass(slots=True)
class Constraints:
    standalone: bool = False
    sentence_final: bool = False
    forbid_inner: bool = False
    forbid_context: list[str] = field(default_factory=list)
    require_context: list[str] = field(default_factory=list)
    context_window: int = 12

    def to_dict(self) -> dict[str, Any]:
        return {
            "standalone": self.standalone,
            "sentence_final": self.sentence_final,
            "forbid_inner": self.forbid_inner,
            "forbid_context": list(self.forbid_context),
            "require_context": list(self.require_context),
            "context_window": self.context_window,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> Constraints:
        if not raw or not isinstance(raw, dict):
            return cls()
        return cls(
            standalone=bool(raw.get("standalone", False)),
            sentence_final=bool(raw.get("sentence_final", False)),
            forbid_inner=bool(raw.get("forbid_inner", False)),
            forbid_context=[str(x) for x in (raw.get("forbid_context") or [])],
            require_context=[str(x) for x in (raw.get("require_context") or [])],
            context_window=int(raw.get("context_window", 12)),
        )


@dataclass(slots=True)
class InteractionSide:
    lex: list[str] | None = None
    skel: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {}
        if self.lex is not None:
            d["lex"] = list(self.lex)
        if self.skel is not None:
            d["skel"] = list(self.skel)
        return d

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> InteractionSide:
        if not raw or not isinstance(raw, dict):
            return cls()
        lex = [str(x) for x in raw["lex"]] if isinstance(raw.get("lex"), list) else None
        skel = [str(x) for x in raw["skel"]] if isinstance(raw.get("skel"), list) else None
        return cls(lex=lex, skel=skel)


@dataclass(slots=True)
class PatternSpec:
    kind: str  # 'lex' | 'skeleton' | 'interaction'
    terms: list[str] = field(default_factory=list)
    tokens: list[str] = field(default_factory=list)
    trigger: InteractionSide | None = None
    response: InteractionSide | None = None

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "lex":
            return {"kind": "lex", "terms": list(self.terms)}
        if self.kind == "skeleton":
            return {"kind": "skeleton", "tokens": list(self.tokens)}
        if self.kind == "interaction":
            return {
                "kind": "interaction",
                "trigger": (self.trigger or InteractionSide()).to_dict(),
                "response": (self.response or InteractionSide()).to_dict(),
            }
        raise ValueError(f"Unknown pattern kind: {self.kind}")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PatternSpec:
        kind = raw.get("kind")
        if kind == "lex":
            return cls(kind="lex", terms=[str(x) for x in (raw.get("terms") or [])])
        if kind == "skeleton":
            return cls(kind="skeleton", tokens=[str(x) for x in (raw.get("tokens") or [])])
        if kind == "interaction":
            return cls(
                kind="interaction",
                trigger=InteractionSide.from_dict(raw.get("trigger")),
                response=InteractionSide.from_dict(raw.get("response")),
            )
        raise ValueError(f"Unknown pattern kind: {kind}")


@dataclass(slots=True)
class MatcherSpec:
    patterns: list[PatternSpec] = field(default_factory=list)
    constraints: Constraints = field(default_factory=Constraints)
    phonetic: dict[str, list[str]] | None = None
    compiled_readings: dict[str, list[str]] | None = None
    phonetic_strength: float | None = None
    exclude_surface: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "patterns": [p.to_dict() for p in self.patterns],
            "constraints": self.constraints.to_dict(),
            "exclude_surface": list(self.exclude_surface),
        }
        if self.phonetic is not None:
            d["phonetic"] = {k: list(v) for k, v in self.phonetic.items()}
        if self.compiled_readings is not None:
            d["compiled_readings"] = {k: list(v) for k, v in self.compiled_readings.items()}
        if self.phonetic_strength is not None:
            d["phonetic_strength"] = self.phonetic_strength
        return d


def normalize_matcher_spec(raw: Any) -> Any:
    """Legacy flat interaction matcher compatibility normalization."""
    if not isinstance(raw, dict):
        return raw
    pats = raw.get("patterns")
    if not isinstance(pats, list):
        return raw

    def _side(pat: dict[str, Any], lex_key: str, skel_key: str) -> dict[str, list[str]]:
        lex_raw = pat.get(lex_key)
        skel_raw = pat.get(skel_key)
        return {
            "lex": [x for x in lex_raw if isinstance(x, str)] if isinstance(lex_raw, list) else [],
            "skel": [x for x in skel_raw if isinstance(x, str)] if isinstance(skel_raw, list) else [],
        }

    norm_pats = []
    for p in pats:
        if not isinstance(p, dict):
            norm_pats.append(p)
            continue
        k = p.get("kind")
        if k == "lex":
            norm_pats.append({"kind": "lex", "terms": p.get("terms") if isinstance(p.get("terms"), list) else []})
        elif k == "skeleton":
            norm_pats.append({"kind": "skeleton", "tokens": p.get("tokens") if isinstance(p.get("tokens"), list) else []})
        elif k == "interaction":
            if p.get("trigger") and p.get("response"):
                norm_pats.append(p)
            else:
                norm_pats.append({
                    "kind": "interaction",
                    "trigger": _side(p, "trigger_terms", "trigger_tokens"),
                    "response": _side(p, "response_terms", "response_tokens"),
                })
        else:
            norm_pats.append(p)
    return {**raw, "patterns": norm_pats}


def parse_matcher_spec(raw: Any) -> MatcherSpec:
    norm = normalize_matcher_spec(raw)
    if not isinstance(norm, dict):
        raise ValueError("matcher must be an object")
    patterns = [PatternSpec.from_dict(p) for p in (norm.get("patterns") or [])]
    constraints = Constraints.from_dict(norm.get("constraints"))
    phonetic_raw = norm.get("phonetic")
    phonetic = (
        {str(k): [str(x) for x in v] for k, v in phonetic_raw.items() if isinstance(v, list)}
        if isinstance(phonetic_raw, dict)
        else None
    )
    compiled_raw = norm.get("compiled_readings")
    compiled_readings = (
        {str(k): [str(x) for x in v] for k, v in compiled_raw.items() if isinstance(v, list)}
        if isinstance(compiled_raw, dict)
        else None
    )
    ps = norm.get("phonetic_strength")
    phonetic_strength = float(ps) if ps is not None else None
    if phonetic_strength is not None and not (0.0 <= phonetic_strength <= 1.0):
        raise ValueError("phonetic_strength must be in [0, 1]")
    exclude_surface = [str(x) for x in (norm.get("exclude_surface") or [])]
    return MatcherSpec(
        patterns=patterns,
        constraints=constraints,
        phonetic=phonetic,
        compiled_readings=compiled_readings,
        phonetic_strength=phonetic_strength,
        exclude_surface=exclude_surface,
    )


@dataclass(slots=True)
class Lineage:
    parent: str | None = None
    mutation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"parent": self.parent, "mutation": self.mutation}

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> Lineage:
        if not isinstance(raw, dict):
            return cls()
        return cls(parent=raw.get("parent"), mutation=raw.get("mutation"))


@dataclass(slots=True)
class Birth:
    circa: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"circa": self.circa}

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> Birth:
        if not isinstance(raw, dict):
            return cls()
        return cls(circa=raw.get("circa"))


@dataclass(slots=True)
class DriftEntry:
    period: str
    change: str
    evidence: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"period": self.period, "change": self.change, "evidence": self.evidence}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> DriftEntry:
        return cls(
            period=str(raw.get("period", "")),
            change=str(raw.get("change", "")),
            evidence=raw.get("evidence"),
        )


@dataclass(slots=True)
class MemeStats:
    wild_freq_30d: float = 0.0
    peak_freq: float = 0.0
    last_seen: str | None = None
    last_matched_round: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "wild_freq_30d": self.wild_freq_30d,
            "peak_freq": self.peak_freq,
            "last_seen": self.last_seen,
            "last_matched_round": self.last_matched_round,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> MemeStats:
        if not isinstance(raw, dict):
            return cls()
        return cls(
            wild_freq_30d=float(raw.get("wild_freq_30d", 0.0)),
            peak_freq=float(raw.get("peak_freq", 0.0)),
            last_seen=raw.get("last_seen"),
            last_matched_round=int(raw.get("last_matched_round", 0)),
        )


@dataclass(slots=True)
class Meme:
    id: str
    name: str
    card: Card
    aliases: list[str] = field(default_factory=list)
    meme_class: str = "word"
    lineage: Lineage = field(default_factory=Lineage)
    platform: list[str] = field(default_factory=list)
    state: str = "observing"
    birth: Birth = field(default_factory=Birth)
    matcher: MatcherSpec | None = None
    examples: list[str] = field(default_factory=list)
    drift: list[DriftEntry] = field(default_factory=list)
    stats: MemeStats = field(default_factory=MemeStats)
    wild_rounds: list[int] = field(default_factory=list)
    revived_pending: int = 0
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)


@dataclass(slots=True)
class Candidate:
    cid: str
    head: str
    kind_guess: str = "word"
    channel: str = "phrase"
    state: str = "pending"
    z_score: float | None = None
    distinct_videos: int = 0
    distinct_ups: int = 0
    first_seen: str = field(default_factory=now_iso)
    last_seen: str = field(default_factory=now_iso)
    surfs_seen: int = 0
    last_round: int = 0
    triggered_at: str | None = None
    rejected_at: str | None = None
    reject_reason: str | None = None
    evidence_usages: list[UsageSample] = field(default_factory=list)
    related: list[RelatedRef] = field(default_factory=list)
    phonetic_key: str | None = None
    provenance: str = "bilibili"
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)


@dataclass(slots=True)
class InductionOutput:
    name: str
    meme_class: str
    card: Card
    aliases: list[str] = field(default_factory=list)
    birth_circa: str | None = None
    examples: list[str] = field(default_factory=list)
    matcher: MatcherSpec | None = None
    lineage_parent: str | None = None
    lineage_mutation: str | None = None
    notes: str | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> InductionOutput:
        if not isinstance(raw, dict):
            raise ValueError("entry must be a JSON object")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("entry.name must be a non-empty string")
        meme_class = raw.get("class")
        if meme_class not in KINDS:
            raise ValueError(f"entry.class must be one of {KINDS}, got {meme_class!r}")
        card = Card.from_dict(raw.get("card") or {})
        matcher_raw = raw.get("matcher")
        matcher = parse_matcher_spec(matcher_raw) if matcher_raw is not None else None
        return cls(
            name=name.strip(),
            aliases=[str(x) for x in (raw.get("aliases") or [])],
            meme_class=meme_class,
            birth_circa=raw.get("birth_circa"),
            card=card,
            examples=[str(x) for x in (raw.get("examples") or [])],
            matcher=matcher,
            lineage_parent=raw.get("lineage_parent"),
            lineage_mutation=raw.get("lineage_mutation"),
            notes=raw.get("notes"),
        )


def terms_of(m: Meme) -> list[str]:
    return [m.name, *m.aliases]
