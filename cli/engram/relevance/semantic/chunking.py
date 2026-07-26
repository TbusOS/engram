"""Split a long asset body into retrieval chunks (T-215).

Pure stdlib text handling: no model, no tokenizer, no network, no file
access — so it adds no failure mode to the semantic layer and works
identically under the local and remote backends.

Why bytes and not characters or tokens: the budget has to keep a chunk
under the models' 512-token limit in both English and Chinese, and the
remote backend has no local tokenizer to ask. UTF-8 byte length is
language-aware for free (Latin text runs about 4 bytes per token, CJK
about 3 bytes per character at well under one token per byte), and it is
the same unit the gate's own estimator uses (``_TOKENS_PER_BYTE = 0.25``).

The design decisions behind the algorithm are in
``docs/superpowers/specs/2026-07-26-chunk-level-retrieval-design.md`` §5.
"""

from __future__ import annotations

import re

# Blank-line boundaries: markdown paragraphs, list groups and fenced blocks
# in curated assets, and speaker turns in transcripts.
_BLOCK_SPLIT = re.compile(r"\n\s*\n")


def chunk_body(
    body: str,
    *,
    max_bytes: int,
    overlap_bytes: int,
    min_body_bytes: int,
) -> list[str]:
    """Split ``body`` into chunks of at most ``max_bytes`` UTF-8 bytes.

    A body at or under ``min_body_bytes`` is returned as a single chunk,
    unchanged — below that size the model already reads the whole thing, so
    chunking cannot help and must not perturb the existing numbers.

    Chunks are packed from blank-line-separated blocks; a block bigger than
    the budget is hard-split at whitespace (at the byte limit when a block
    has no whitespace at all, so a base64 blob still terminates). Each chunk
    after the first is prefixed with up to ``overlap_bytes`` of its
    predecessor's tail, cut at a whitespace boundary, so a fact straddling a
    seam lands whole in at least one chunk.

    Raises ``ValueError`` for budgets that cannot produce progress.
    """
    if max_bytes < 1:
        raise ValueError(f"max_bytes must be >= 1, got {max_bytes}")
    if overlap_bytes < 0:
        raise ValueError(f"overlap_bytes must be >= 0, got {overlap_bytes}")
    if overlap_bytes * 2 > max_bytes:
        raise ValueError(
            f"overlap_bytes ({overlap_bytes}) must be at most half of "
            f"max_bytes ({max_bytes}) — larger overlap makes no progress"
        )

    if _size(body) <= min_body_bytes:
        return [body]

    blocks = [b for b in _BLOCK_SPLIT.split(body) if b.strip()]
    if not blocks:
        return [body]

    units: list[str] = []
    for block in blocks:
        units.extend(_hard_split(block, max_bytes))

    packed = _pack(units, max_bytes)
    if overlap_bytes == 0:
        return packed
    return _with_overlap(packed, overlap_bytes, max_bytes)


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _hard_split(block: str, max_bytes: int) -> list[str]:
    """Cut an oversized block at whitespace, falling back to the byte limit."""
    if _size(block) <= max_bytes:
        return [block]

    pieces: list[str] = []
    rest = block
    while _size(rest) > max_bytes:
        head = _take_bytes(rest, max_bytes)
        cut = _last_whitespace(head)
        # No whitespace to cut at (base64, a CJK run, one long word): take the
        # byte-bounded head. Progress is what matters — never loop forever.
        if cut <= 0:
            cut = len(head)
        pieces.append(rest[:cut].strip() or rest[:cut])
        rest = rest[cut:].lstrip()
    if rest:
        # Same treatment as the earlier pieces: a hard-split boundary must not
        # leave a chunk starting or ending on whitespace. ``or rest`` keeps a
        # whitespace-only remainder rather than emitting an empty chunk.
        pieces.append(rest.strip() or rest)
    return pieces


def _take_bytes(text: str, limit: int) -> str:
    """The longest prefix of ``text`` that fits ``limit`` UTF-8 bytes.

    Encode once and decode the truncated buffer, dropping a partial
    trailing character — cheaper and simpler than growing a prefix
    character by character.
    """
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore")


def _last_whitespace(text: str) -> int:
    for i in range(len(text) - 1, 0, -1):
        if text[i].isspace():
            return i
    return -1


def _pack(units: list[str], max_bytes: int) -> list[str]:
    """Greedily join units into chunks, separated by a blank line."""
    chunks: list[str] = []
    current: list[str] = []
    current_size = 0
    for unit in units:
        unit_size = _size(unit)
        joiner = 2 if current else 0  # the "\n\n" between units
        if current and current_size + joiner + unit_size > max_bytes:
            chunks.append("\n\n".join(current))
            current = [unit]
            current_size = unit_size
            continue
        current.append(unit)
        current_size += joiner + unit_size
    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _with_overlap(chunks: list[str], overlap_bytes: int, max_bytes: int) -> list[str]:
    """Prefix each chunk with the previous chunk's whitespace-cut tail.

    The prefix is trimmed so the result still fits ``max_bytes``: the budget
    is a hard promise to the models, overlap is an improvement on top of it.
    """
    out: list[str] = [chunks[0]]
    for i in range(1, len(chunks)):
        room = max_bytes - _size(chunks[i])
        budget = min(overlap_bytes, max(0, room - 1))  # -1 for the joining space
        tail = _tail(chunks[i - 1], budget)
        out.append(f"{tail} {chunks[i]}" if tail else chunks[i])
    return out


def _tail(text: str, limit: int) -> str:
    """The last ``limit`` bytes of ``text``, cut at a whitespace boundary."""
    if limit <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    piece = raw[-limit:].decode("utf-8", errors="ignore")
    for i, ch in enumerate(piece):
        if ch.isspace():
            return piece[i + 1 :].strip()
    return piece.strip()
