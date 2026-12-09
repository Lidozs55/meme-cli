"""Image perceptual hashing (64-bit pHash) powered by Pillow + imagehash."""

from __future__ import annotations

import io

import imagehash
from PIL import Image


def phash_bytes(data: bytes) -> str | None:
    """Compute a 16-hex-char 64-bit pHash from raw image bytes."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            h = imagehash.phash(img.convert("L"), hash_size=8)
            return str(h).zfill(16)
    except Exception:
        return None


def hamming(h1: str, h2: str) -> int:
    """Hamming distance between two 64-bit hex pHash strings."""
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return 64
