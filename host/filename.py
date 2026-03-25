"""Filename sanitization helpers for safe local output names."""

from __future__ import annotations

import re
import unicodedata

_INVALID_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_TRAILING_DOTS_SPACES_RE = re.compile(r"[.\s]+$")
_WHITESPACE_RE = re.compile(r"\s+")
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(
    name: str, *, default: str = "download", max_length: int = 200
) -> str:
    """Return a Windows-safe filename while preserving readable unicode.

    The function strips path traversal segments, removes characters that are
    invalid on Windows, rewrites reserved device names, trims unsafe trailing
    dots/spaces, and caps the final output length.
    """

    if max_length < 1:
        raise ValueError("max_length must be at least 1")

    cleaned = _normalize_input(name)
    if not cleaned:
        cleaned = default

    cleaned = _rewrite_traversal(cleaned)
    cleaned = _INVALID_CHARS_RE.sub("_", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = _TRAILING_DOTS_SPACES_RE.sub("", cleaned)

    if not cleaned or cleaned in {".", ".."}:
        cleaned = default

    cleaned = _rewrite_reserved_device_name(cleaned, default=default)
    cleaned = _truncate_filename(cleaned, max_length=max_length)
    cleaned = _TRAILING_DOTS_SPACES_RE.sub("", cleaned)

    if not cleaned or cleaned in {".", ".."}:
        return default[:max_length]

    return cleaned


def _normalize_input(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name)
    return normalized.replace("\x00", "")


def _rewrite_traversal(name: str) -> str:
    parts = re.split(r"[\\/]+", name)
    kept_parts: list[str] = []

    for part in parts:
        stripped = part.strip()
        if not stripped or stripped in {".", ".."}:
            continue
        kept_parts.append(stripped)

    return " ".join(kept_parts)


def _rewrite_reserved_device_name(name: str, *, default: str) -> str:
    stem, suffix = _split_stem_suffix(name)
    if stem.upper() in _RESERVED_NAMES:
        stem = f"_{stem or default}"
    return f"{stem}{suffix}"


def _split_stem_suffix(name: str) -> tuple[str, str]:
    if "." not in name or name.startswith("."):
        return name, ""

    stem, suffix = name.rsplit(".", 1)
    if not stem:
        return name, ""

    return stem, f".{suffix}"


def _truncate_filename(name: str, *, max_length: int) -> str:
    if len(name) <= max_length:
        return name

    stem, suffix = _split_stem_suffix(name)
    if suffix and len(suffix) < max_length:
        stem_limit = max_length - len(suffix)
        stem = stem[:stem_limit].rstrip(". ")
        if not stem:
            stem = "download"[:stem_limit] or "d"
        return f"{stem}{suffix}"

    return name[:max_length].rstrip(". ") or "download"[:max_length]
