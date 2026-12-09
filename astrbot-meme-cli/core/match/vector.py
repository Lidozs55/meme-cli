"""Vector utilities compatible with TS Float32Array little-endian BLOBs."""

from __future__ import annotations

import math
import struct
from typing import Protocol, Sequence


class Embedder(Protocol):
    @property
    def available(self) -> bool: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]] | None: ...


class NullEmbedder:
    """Default zero-dependency embedder that gracefully skips Tier 4 vector fallback."""

    @property
    def available(self) -> bool:
        return False

    def embed(self, texts: Sequence[str]) -> list[list[float]] | None:
        return None


_null_embedder = NullEmbedder()


def get_embedder() -> Embedder:
    return _null_embedder


def vec_to_blob(vec: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def blob_to_vec(blob: bytes | memoryview) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)
