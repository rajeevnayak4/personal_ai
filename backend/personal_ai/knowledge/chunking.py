"""Splitting documents into searchable passages, and near-duplicate fingerprints."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from .extract import Segment

# ~250 tokens: small enough to cite precisely, big enough to keep context.
TARGET_CHARS = 1000
MAX_CHARS = 1400
OVERLAP_CHARS = 150
MAX_CHUNKS = 5000


@dataclass
class Chunk:
    content: str
    location: str | None
    page: int | None


def _pieces(text: str) -> list[str]:
    """Paragraphs, with over-long ones split at sentence ends, then at spaces."""
    out = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= MAX_CHARS:
            out.append(para)
            continue
        sentences = re.split(r"(?<=[.!?])\s+|\n", para)
        buf = ""
        for s in sentences:
            while len(s) > MAX_CHARS:  # no sentence breaks at all (tables, code)
                cut = s.rfind(" ", 0, TARGET_CHARS)
                cut = cut if cut > TARGET_CHARS // 2 else TARGET_CHARS
                if buf:
                    out.append(buf)
                    buf = ""
                out.append(s[:cut].strip())
                s = s[cut:].strip()
            if buf and len(buf) + len(s) + 1 > TARGET_CHARS:
                out.append(buf)
                buf = s
            else:
                buf = f"{buf} {s}".strip()
        if buf:
            out.append(buf)
    return out


def _tail(text: str) -> str:
    """The last ~OVERLAP_CHARS of a chunk, starting at a word boundary."""
    if len(text) <= OVERLAP_CHARS:
        return text
    tail = text[-OVERLAP_CHARS:]
    space = tail.find(" ")
    return tail[space + 1:] if 0 <= space < 40 else tail


def chunk_segments(segments: list[Segment]) -> list[Chunk]:
    """Passages of about TARGET_CHARS that never cross a page or section."""
    chunks: list[Chunk] = []
    for seg in segments:
        buf = ""
        for piece in _pieces(seg.text):
            if buf and len(buf) + len(piece) + 2 > TARGET_CHARS:
                chunks.append(Chunk(buf, seg.location, seg.page))
                buf = f"{_tail(buf)}\n\n{piece}" if len(piece) < TARGET_CHARS else piece
            else:
                buf = f"{buf}\n\n{piece}" if buf else piece
        if buf.strip():
            # Merge a tiny leftover into the previous chunk of the same place.
            if chunks and len(buf) < 200 and chunks[-1].location == seg.location \
                    and len(chunks[-1].content) + len(buf) <= MAX_CHARS:
                chunks[-1].content += "\n\n" + buf
            else:
                chunks.append(Chunk(buf, seg.location, seg.page))
        if len(chunks) >= MAX_CHUNKS:
            break
    return chunks[:MAX_CHUNKS]


# ---- near-duplicate detection (MinHash over word 5-grams) ----------------
SIGNATURE_SIZE = 64
SHINGLE = 5
NEAR_DUPLICATE = 0.8  # estimated Jaccard similarity of the word 5-grams
_SEEDS = [int.from_bytes(hashlib.sha256(str(i).encode()).digest()[:8], "big") for i in range(SIGNATURE_SIZE)]
_MASK = (1 << 64) - 1


def fingerprint(text: str) -> list[int] | None:
    words = re.findall(r"\w+", text.lower())
    if len(words) < SHINGLE * 4:
        return None  # too short to compare meaningfully
    hashes = {int.from_bytes(hashlib.blake2b(" ".join(words[i:i + SHINGLE]).encode(), digest_size=8).digest(), "big")
              for i in range(len(words) - SHINGLE + 1)}
    return [min(((h ^ seed) * 0x9E3779B97F4A7C15) & _MASK for h in hashes) for seed in _SEEDS]


def similarity(a: list[int], b: list[int]) -> float:
    return sum(x == y for x, y in zip(a, b)) / SIGNATURE_SIZE
